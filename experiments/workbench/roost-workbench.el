;;; roost-workbench.el --- Experimental task-centric workspace -*- lexical-binding: t; -*-
;; Copyright (C) 2026 Clay Sheaff
;; SPDX-License-Identifier: GPL-3.0-or-later
;; Package-Requires: ((emacs "29.1"))
;; Version: 0.0.1
;;; Commentary:
;; A deliberately opt-in, read-only overview. No servers, timers or task writes.
;; Native actions hand off to the existing Roost commands. External providers
;; supply metadata only; they own execution, authorization and artifacts.
;;; Code:
(require 'cl-lib)
(require 'button)
(require 'seq)
(require 'subr-x)
(require 'url-parse)
(require 'browse-url)

(declare-function roost-tasks "roost")
(declare-function roost--attention-status "roost")
(declare-function roost--waiting-p "roost")
(declare-function roost--offers "roost")
(declare-function roost-open-task "roost")
(declare-function roost-review "roost")
(declare-function roost-workbench--committed-diff "roost-workbench-review" (task))

(defgroup roost-workbench nil "Experimental engineering workspace." :group 'tools)
(defface roost-workbench-heading '((t :inherit font-lock-function-name-face :weight semibold))
  "Section and initiative headings." :group 'roost-workbench)
(defface roost-workbench-muted '((t :inherit shadow))
  "Source information." :group 'roost-workbench)
(defface roost-workbench-task '((t :inherit default))
  "Focusable row." :group 'roost-workbench)
(defface roost-workbench-attention '((t :inherit warning :weight semibold))
  "Human attention." :group 'roost-workbench)
(defface roost-workbench-selected '((t :inherit font-lock-keyword-face :weight bold))
  "Current primary view." :group 'roost-workbench)

(defconst roost-workbench--groups
  '((attention . "Needs you") (offer . "Proposed") (review . "Ready for review")
    (working . "Working") (queued . "Queued") (unavailable . "Unavailable")
    (other . "Other / seen") (done . "Done")))
(defvar-local roost-workbench--providers nil)
(defvar-local roost-workbench--rows nil)
(defvar-local roost-workbench--errors nil)
(defvar-local roost-workbench--view '(attention))
(defvar-local roost-workbench--history nil)
(defvar-local roost-workbench--source-label nil)
(defvar-local roost-workbench--last-task nil)

(defun roost-workbench--text (value &optional fallback)
  "Display VALUE as one plain line, without provider text properties."
  (if (and (stringp value) (not (string-empty-p value)))
      (replace-regexp-in-string
       "[[:cntrl:]\u202a-\u202e\u2066-\u2069]" " "
       (substring-no-properties value))
    (or fallback "")))

(defun roost-workbench--validate (namespace items)
  "Validate minimal provider contract: qualified IDs and known state."
  (unless (proper-list-p items) (error "Expected a list of task records"))
  (let ((seen (make-hash-table :test 'equal)))
    (dolist (item items)
      (let ((id (plist-get item :id)))
        (unless (and (proper-list-p id) (>= (length id) 2)
                     (eq (car id) namespace)
                     (cl-every (lambda (x) (and (stringp x) (not (string-empty-p x))))
                               (cdr id))
                     (stringp (plist-get item :title))
                     (proper-list-p (plist-get item :initiative))
                     (plist-get item :initiative)
                     (stringp (plist-get item :initiative-title))
                     (assq (plist-get item :state) roost-workbench--groups)
                     (not (gethash id seen)))
          (error "Invalid or duplicate task identity/state"))
        (puthash id t seen))))
  items)

(defun roost-workbench--load ()
  "Read registered providers on explicit refresh only. Fail independently."
  (setq roost-workbench--errors nil roost-workbench--rows nil)
  (dolist (provider roost-workbench--providers)
    (condition-case err
        (setq roost-workbench--rows
              (append roost-workbench--rows
                      (roost-workbench--validate (car provider) (funcall (cdr provider)))))
      (error (push (cons (car provider) (error-message-string err))
                   roost-workbench--errors)))))

(defun roost-workbench--find (id)
  (seq-find (lambda (row) (equal id (plist-get row :id))) roost-workbench--rows))

(defun roost-workbench--group-title (state)
  (or (cdr (assq state roost-workbench--groups)) "Unknown"))

(defun roost-workbench--button (label callback &optional face key)
  (insert-text-button label 'action (lambda (_) (funcall callback))
                      'follow-link t 'face (or face 'roost-workbench-task)
                      'roost-workbench-key key))

(defun roost-workbench--heading (label)
  (insert (propertize label 'face 'roost-workbench-heading) "\n"))

(defun roost-workbench--row (row &optional related-to)
  "Insert ROW, showing its own state when linked from task RELATED-TO."
  (let* ((id (plist-get row :id))
         (title (roost-workbench--text (plist-get row :title) "Untitled"))
         (source (roost-workbench--text (plist-get row :source) "Unknown provider"))
         (host (roost-workbench--text (plist-get row :host)))
         ;; Related tasks have no status group.  Their shared initiative
         ;; appears in the open task's details instead of on every button.
         (state (when related-to
                  (concat "  ·  " (roost-workbench--group-title (plist-get row :state)))))
         (context (unless (or (eq 'initiative (car roost-workbench--view))
                              (and related-to
                                   (equal (plist-get row :initiative)
                                          (plist-get related-to :initiative))
                                   (equal (plist-get row :initiative-title)
                                          (plist-get related-to :initiative-title))))
                    (concat "  ·  " (roost-workbench--text (plist-get row :initiative-title)))))
         (suffix (concat state context "  ·  " source
                         (unless (string-empty-p host) (concat " / " host)))))
    (insert "  ")
    (let ((start (point)))
      (roost-workbench--button
       (concat title suffix)
       (lambda () (roost-workbench--navigate (list 'task id))) nil (list 'task id))
      (add-face-text-property (+ start (length title)) (point) 'roost-workbench-muted))
    (insert "\n")))

(defun roost-workbench--render-group (group rows)
  (when rows
    (roost-workbench--heading (format "%s  %d" (roost-workbench--group-title group) (length rows)))
    (dolist (row rows) (roost-workbench--row row))
    (insert "\n")))

(defun roost-workbench--grouped (rows states)
  (dolist (state states)
    (roost-workbench--render-group state
      (seq-filter (lambda (row) (eq state (plist-get row :state))) rows))))

(defun roost-workbench--initiatives ()
  (let (groups)
    (dolist (row roost-workbench--rows)
      (let* ((key (plist-get row :initiative))
             (group (assoc key groups)))
        (if group (setcdr group (append (cdr group) (list row)))
          (push (list key row) groups))))
    (nreverse groups)))

(defun roost-workbench--projects ()
  (dolist (group (roost-workbench--initiatives))
    (let* ((id (car group)) (rows (cdr group)) (total (length rows))
           (title (roost-workbench--text (plist-get (car rows) :initiative-title))))
      (roost-workbench--button
       (concat title (propertize (format "   %d %s" total (if (= total 1) "task" "tasks"))
                                 'roost-workbench-project-total t))
       (lambda () (roost-workbench--navigate (list 'initiative id)))
       'roost-workbench-heading (list 'initiative id))
      (insert "\n")
      (dolist (state '(attention offer review working queued unavailable other done))
        (let ((n (seq-count (lambda (row) (eq state (plist-get row :state))) rows)))
          (when (> n 0)
            (insert "  " (propertize (number-to-string n) 'roost-workbench-state-count t
                                     'face 'roost-workbench-muted)
                    (propertize (concat " " (roost-workbench--group-title state))
                                'face 'roost-workbench-muted)))))
      (insert "\n\n"))))

(defun roost-workbench--safe-link-p (url)
  "Links are HTTPS without embedded credentials. Never auto-open them."
  (when (and (stringp url) (not (string-match-p "[[:cntrl:] ]" url)))
    (condition-case nil
        (let ((parsed (url-generic-parse-url url)))
          (and (equal (url-type parsed) "https")
               (url-host parsed) (not (string-empty-p (url-host parsed)))
               (not (url-user parsed)) (not (url-password parsed))))
      (error nil))))

(defun roost-workbench--artifact-run (artifact runs)
  "Return the unique run named by ARTIFACT, if any."
  (let* ((id (plist-get artifact :run-id))
         (matches (when (and (stringp id) (not (string-empty-p id)))
                    (seq-filter (lambda (run) (equal id (plist-get run :id))) runs))))
    (and (= (length matches) 1) (car matches))))

(cl-defun roost-workbench--artifact-provenance
    (artifact runs &optional (run (roost-workbench--artifact-run artifact runs)))
  "Describe explicit run ownership of ARTIFACT, without inferring links."
  (let ((id (plist-get artifact :run-id))
        (revision (plist-get artifact :revision)))
    (concat
     (when id
       (if run
           (concat " · " (roost-workbench--text id)
                   (when-let* ((state (plist-get run :state)))
                     (concat " (" (roost-workbench--text state) ")")))
         (concat " · unverified run " (roost-workbench--text id "unknown"))))
     (when revision (concat " · rev " (roost-workbench--text revision))))))

(defun roost-workbench--artifact-keys (task artifacts)
  "Return one focus key per artifact, nil for incomplete or duplicate IDs.
Count even unavailable renditions.  A URL is never an identity."
  (let ((counts (make-hash-table :test 'equal)) keys)
    (dolist (artifact artifacts)
      (let* ((parts (list (plist-get artifact :run-id) (plist-get artifact :revision)
                          (plist-get artifact :id)))
             (key (when (cl-every (lambda (s) (and (stringp s) (not (string-blank-p s)))) parts)
                    (append (list 'artifact task) parts))))
        (when key (cl-incf (gethash key counts 0)))
        (push key keys)))
    (mapcar (lambda (key) (and key (= 1 (gethash key counts)) key)) (nreverse keys))))

(defun roost-workbench--artifact (artifact &optional runs key)
  (let* ((label (roost-workbench--text (plist-get artifact :title) "Artifact"))
         (kind (roost-workbench--text (plist-get artifact :kind)))
         (url (plist-get artifact :url))
         (linked (roost-workbench--safe-link-p url))
         (run (roost-workbench--artifact-run artifact runs)))
    (insert "  ")
    (if linked
        (roost-workbench--button label
          (lambda ()
            (when (yes-or-no-p (format "Open %s? " url)) (browse-url url)))
          nil (and run key))
      (insert label))
    (insert (propertize (concat "  " kind (roost-workbench--artifact-provenance artifact runs run))
                        'face 'roost-workbench-muted
                        'roost-workbench-artifact-state (or (plist-get run :state) 'unknown)))
    (unless linked
      (insert (propertize " · no link available" 'face 'roost-workbench-muted)))
    (insert "\n")))

(defun roost-workbench--native-action (id command)
  "Resolve native ID afresh; never reuse a stale raw record."
  (unless (and (eq (car id) 'roost) (equal (length id) 3) (featurep 'roost)
               (or (equal (nth 1 id) "local:") (string-prefix-p "ssh:" (nth 1 id))))
    (user-error "No native Roost task available"))
  (let* ((host (nth 1 id)) (local (equal host "local:"))
         (task (seq-find (lambda (row)
                          (and (equal (if local nil (substring host 4)) (alist-get 'host row))
                               (equal (nth 2 id) (alist-get 'id row))))
                        (roost-tasks))))
    (unless task (user-error "Task is not in the current Roost cache"))
    (funcall command task)))

(defun roost-workbench--task (id)
  (if-let* ((row (roost-workbench--find id)))
      (let* ((parent-id (plist-get row :parent))
             (children (seq-filter (lambda (x) (equal id (plist-get x :parent)))
                                   roost-workbench--rows))
             (initiative (roost-workbench--text (plist-get row :initiative-title))))
        (roost-workbench--heading (roost-workbench--text (plist-get row :title)))
        (insert (format "%s  ·  %s  ·  %s"
                        (roost-workbench--group-title (plist-get row :state))
                        (roost-workbench--text (plist-get row :source))
                        (roost-workbench--text (plist-get row :host))))
        (when (and (or parent-id children) (not (string-empty-p initiative)))
          (insert "  ·  " initiative))
        (insert "\n\n")
        (when (plist-get row :note)
          (insert (roost-workbench--text (plist-get row :note)) "\n\n"))
        (when (and (eq (car id) 'roost) (= (length id) 3)
                   (eq (cdr (assq 'roost roost-workbench--providers))
                       'roost-workbench--native))
          (roost-workbench--button "Open Roost workspace"
            (lambda () (roost-workbench--native-action id #'roost-open-task))
            nil (list 'native id #'roost-open-task))
          (insert "    ")
          (roost-workbench--button "Review worktree"
            (lambda () (roost-workbench--native-action id #'roost-review))
            nil (list 'native id #'roost-review))
          (when (plist-get row :local-branch)
            (insert "    ")
            (roost-workbench--button "Committed diff"
              (lambda ()
                (require 'roost-workbench-review)
                (roost-workbench--native-action id #'roost-workbench--committed-diff))
              nil (list 'native id #'roost-workbench--committed-diff)))
          (insert "\n\n"))
        (roost-workbench--heading "Runs")
        (if-let* ((runs (plist-get row :runs)))
            (dolist (run runs)
              (insert "  " (roost-workbench--text (plist-get run :title)) "  ·  "
                      (roost-workbench--text (plist-get run :host))
                      (or (when-let* ((id (plist-get run :id)))
                            (concat "  ·  " (roost-workbench--text id))) "")
                      (or (when-let* ((state (plist-get run :state)))
                            (concat "  ·  " (roost-workbench--text state))) "")
                      "\n"))
          (insert "  No run recorded\n"))
        (insert "\n")
        (roost-workbench--heading "Artifacts")
        (if-let* ((artifacts (plist-get row :artifacts)))
            (cl-mapc (lambda (artifact key)
                       (roost-workbench--artifact artifact (plist-get row :runs) key))
                     artifacts (roost-workbench--artifact-keys id artifacts))
          (insert "  None recorded\n"))
        (insert "\n")
        (roost-workbench--heading "Related work")
        (when parent-id
          (if-let* ((parent (roost-workbench--find parent-id)))
              (progn (insert "Parent\n") (roost-workbench--row parent row))
            (insert "  Parent not in this snapshot\n")))
        (when children
          (insert "Children\n")
          (dolist (child children) (roost-workbench--row child row))))
    (insert "Task no longer in the current snapshot. Go back to see available work.\n")))

(defun roost-workbench--render ()
  (let ((inhibit-read-only t))
    (erase-buffer)
    (let ((kind (car roost-workbench--view)))
      (dolist (nav '((attention . "Attention") (projects . "Projects")))
        (roost-workbench--button (cdr nav)
          (lambda () (roost-workbench--navigate (list (car nav))))
          (if (or (eq kind (car nav))
                  (and (eq kind 'initiative) (eq (car nav) 'projects)))
              'roost-workbench-selected 'roost-workbench-task)
          (list 'nav (car nav)))
        (insert "     "))
      (if (and roost-workbench--last-task (roost-workbench--find roost-workbench--last-task))
          (roost-workbench--button "Workspace" #'roost-workbench-workspace
            (if (eq kind 'task) 'roost-workbench-selected 'roost-workbench-task)
            '(nav workspace))
        (insert (propertize "Workspace" 'face 'roost-workbench-muted)))
      (insert "\n" (propertize roost-workbench--source-label 'face 'roost-workbench-muted) "\n\n")
      (dolist (err (reverse roost-workbench--errors))
        (insert (propertize (format "%s unavailable: %s\n" (car err)
                                   (roost-workbench--text (cdr err)))
                            'face 'roost-workbench-attention)))
      (pcase roost-workbench--view
        ('(attention)
         (let ((rows (seq-filter (lambda (row) (memq (plist-get row :state)
                                                    '(attention offer review unavailable)))
                                 roost-workbench--rows)))
           (if rows (roost-workbench--grouped rows '(attention offer review unavailable))
             (insert (if roost-workbench--errors "Attention status incomplete.\n"
                       "No recorded work needs you.\n")))))
        ('(projects) (roost-workbench--projects))
        (`(initiative ,id)
         (let ((rows (seq-filter (lambda (row) (equal id (plist-get row :initiative)))
                                 roost-workbench--rows)))
           (roost-workbench--heading (roost-workbench--text (plist-get (car rows) :initiative-title)
                                                          "Initiative no longer available"))
           (roost-workbench--grouped rows (mapcar #'car roost-workbench--groups))))
        (`(task ,id) (roost-workbench--task id)))
      (goto-char (point-min)))))

(defun roost-workbench--focus-key ()
  (when-let* ((button (button-at (point))))
    (button-get button 'roost-workbench-key)))

(defun roost-workbench--restore-focus (key)
  (when key
    (let ((button (next-button (point-min) t)))
      (while (and button (not (equal key (button-get button 'roost-workbench-key))))
        (setq button (next-button (button-end button))))
      (when button (goto-char (button-start button))))))

(defun roost-workbench--navigate (view)
  (unless (equal view roost-workbench--view)
    (push (cons roost-workbench--view (roost-workbench--focus-key)) roost-workbench--history)
    (setq roost-workbench--view view)
    (when (eq 'task (car view))
      (setq roost-workbench--last-task (cadr view)))
    (roost-workbench--render)))
(defun roost-workbench-attention () (interactive) (roost-workbench--navigate '(attention)))
(defun roost-workbench-projects () (interactive) (roost-workbench--navigate '(projects)))
(defun roost-workbench-workspace ()
  "Return directly to the most recently opened task if it still exists."
  (interactive)
  (unless (and roost-workbench--last-task (roost-workbench--find roost-workbench--last-task))
    (user-error "Open a task first"))
  (roost-workbench--navigate (list 'task roost-workbench--last-task)))
(defun roost-workbench-back ()
  (interactive)
  (if roost-workbench--history
      (let ((previous (pop roost-workbench--history)))
        (setq roost-workbench--view (car previous))
        (roost-workbench--render)
        (roost-workbench--restore-focus (cdr previous)))
    (user-error "No previous view")))
(defun roost-workbench-refresh ()
  (interactive)
  (let ((key (roost-workbench--focus-key)))
    (roost-workbench--load) (roost-workbench--render)
    (roost-workbench--restore-focus key)))
(defvar roost-workbench-mode-map
  (let ((map (make-sparse-keymap)))
    (define-key map (kbd "a") #'roost-workbench-attention)
    (define-key map (kbd "p") #'roost-workbench-projects)
    (define-key map (kbd "w") #'roost-workbench-workspace)
    (define-key map (kbd "b") #'roost-workbench-back)
    (define-key map (kbd "g") #'roost-workbench-refresh)
    (define-key map (kbd "TAB") #'forward-button)
    (define-key map (kbd "<backtab>") #'backward-button)
    (define-key map (kbd "RET") #'push-button)
    map))
(define-derived-mode roost-workbench-mode special-mode "Workbench"
  "Experimental task-focused workspace.
Keys: a Attention, p Projects, w Workspace, b Back, g Refresh."
  (setq-local truncate-lines nil)
  (setq-local word-wrap t)
  (setq-local header-line-format "  a Attention  p Projects  w Workspace  b Back  g Refresh  TAB/RET"))
(defun roost-workbench-open (providers label)
  "Open a new workbench with PROVIDERS, an alist of unique namespace/function.
A provider returns task plists. It is responsible for authorized, read-only
metadata retrieval; this package does not schedule polls. LABEL identifies
the snapshot and whether it is simulated or cached."
  (unless (and (proper-list-p providers)
               (cl-every (lambda (p) (and (symbolp (car p)) (functionp (cdr p)))) providers)
               (= (length providers) (length (delete-dups (mapcar #'car providers)))))
    (user-error "Provider namespaces must be unique"))
  (let ((buffer (generate-new-buffer "*Roost Workbench*")))
    (with-current-buffer buffer
      (roost-workbench-mode)
      (setq roost-workbench--providers providers roost-workbench--source-label (roost-workbench--text label))
      (roost-workbench-refresh))
    (pop-to-buffer buffer)
    buffer))

(defun roost-workbench--native-host (host)
  (if host (concat "ssh:" host) "local:"))
(defun roost-workbench--native-id (task)
  (list 'roost (roost-workbench--native-host (alist-get 'host task)) (alist-get 'id task)))
(defun roost-workbench--local-branch-p (task)
  "Check cached metadata only.  Verify the actual refs on activation."
  (and (null (alist-get 'host task))
       (alist-get 'worktreeComplete task t)
       (not (alist-get 'worktreeHead task))
       (cl-every (lambda (field)
                   (let ((s (alist-get field task))) (and (stringp s) (not (string-empty-p s)))))
                 '(worktree repo branch baseCommit integrationBranch))))
(defun roost-workbench--native-state (status waiting)
  (cond ((and waiting (member status '("permission" "prompt" "error" "failed" "crashed" "exited"
                                      "interrupted" "comments" "ci failed" "conflicts"))) 'attention)
        ((and waiting (member status '("ready" "to merge"))) 'review)
        ((member status '("starting" "running" "background")) 'working)
        ((equal status "offline") 'unavailable)
        ((equal status "merged") 'done)
        (t 'other)))
(defun roost-workbench--native ()
  "Adapt the current Roost cache without starting a watcher or accessing disk."
  (unless (featurep 'roost) (user-error "Load Roost before using its cached snapshot"))
  (let (rows)
    (dolist (task (roost-tasks))
      (let* ((id (roost-workbench--native-id task))
             (host (or (alist-get 'host task) "local"))
             (repo (or (alist-get 'repo task) "Conversations"))
             (initiative (list 'roost (nth 1 id) repo))
             (name (file-name-nondirectory (directory-file-name repo)))
             (pr (alist-get 'url (alist-get 'pr task)))
             (parent (alist-get 'parent task)))
        (push (list :id id :initiative initiative :initiative-title name
                    :title (alist-get 'name task) :source "Roost" :host host
                    :local-branch (roost-workbench--local-branch-p task)
                    :state (roost-workbench--native-state (roost--attention-status task)
                                                         (roost--waiting-p task))
                    :parent (when parent (list 'roost (nth 1 id) parent))
                    :runs (list (list :title (or (alist-get 'agent task) "Agent") :host host))
                    :artifacts (when pr (list (list :title "Pull request" :kind "PR" :url pr))))
              rows)
        (dolist (offer (roost--offers task))
          (push (list :id (append id (list (alist-get 'id offer)))
                      :initiative initiative :initiative-title name
                      :title (alist-get 'title offer) :source "Roost offer" :host host
                      :state 'offer :parent id :note "Open the parent in Roost to decide on this offer.")
                rows))))
    (nreverse rows)))

;;;###autoload
(defun roost-workbench-roost ()
  "Open an explicitly requested view of Roost's in-memory task cache."
  (interactive)
  (roost-workbench-open '((roost . roost-workbench--native))
                        "Roost cached snapshot · g rebuilds from cache; refresh hosts in Roost"))

(provide 'roost-workbench)
;;; roost-workbench.el ends here

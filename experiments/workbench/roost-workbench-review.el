;;; roost-workbench-review.el --- Committed local changes -*- lexical-binding: t; -*-
;; SPDX-License-Identifier: GPL-3.0-or-later
(require 'roost-workbench)
(declare-function roost--git-output "roost" (task &rest args))
(declare-function roost--caught-up "roost" (task branch))
(declare-function roost--magit-buffer-refreshed "roost" ())
(declare-function magit-diff-setup-buffer "magit-diff" (range typearg args files &optional type locked))
(declare-function magit-get-mode-buffer "magit-mode" (mode &optional value frame))
(declare-function magit-set-header-line-format "magit-base" (string))
(declare-function magit-refresh-buffer "magit-mode")
(declare-function magit-diff-visit-file "magit-diff")
(declare-function magit-diff--file "magit-diff" ())
(declare-function magit-jump-to-diffstat-or-diff "magit-diff")
(defvar magit-display-buffer-function)
(defvar magit-save-repository-buffers)
(defvar magit-section-mode-map)
(defvar magit-refresh-buffer-hook)

(defun roost-workbench--commits (task)
  "Pin TASK's Roost fork point and tip, refusing uncertain comparisons."
  (unless (and (roost-workbench--local-branch-p task)
               (cl-every (lambda (path)
                           (and (file-name-absolute-p path) (not (file-remote-p path))
                                (file-directory-p path)))
                         (list (alist-get 'worktree task) (alist-get 'repo task))))
    (user-error "A local task with a known branch and base is required"))
  (cl-flet ((git (&rest args)
              (if-let* ((out (apply #'roost--git-output task args)))
                  (string-trim-right out)
                (user-error "Cannot verify task history")))
            (oid (s) (string-match-p "\\`[0-9a-f]\\{40\\}\\(?:[0-9a-f]\\{24\\}\\)?\\'" s)))
    (let ((base (alist-get 'baseCommit task))
          (branch (alist-get 'branch task))
          (target (alist-get 'integrationBranch task)))
      (unless (and (oid base)
                   (equal (git "symbolic-ref" "HEAD") (concat "refs/heads/" branch))
                   (file-equal-p (git "rev-parse" "--show-toplevel") (alist-get 'worktree task))
                   (file-equal-p (git "rev-parse" "--path-format=absolute" "--git-common-dir")
                                 (git "-C" (alist-get 'repo task) "rev-parse"
                                      "--path-format=absolute" "--git-common-dir")))
        (user-error "Task checkout changed or base is unknown"))
      (git "check-ref-format" (concat "refs/heads/" target))
      (let* ((tip (git "rev-parse" "--verify" (concat "refs/heads/" branch "^{commit}")))
             (ref (roost--caught-up task target))
             (merged (git "merge-base" "--all" ref tip)))
        (unless (and (oid tip) (oid merged) (equal tip (git "rev-parse" "--verify" "HEAD"))
                     (equal tip (or (alist-get 'branchTip task) tip)))
          (user-error "Stale branch or ambiguous merge base"))
        ;; As in roost--fork-point, never include a parent task's commits.
        (git "merge-base" "--is-ancestor" base tip)
        (cons (if (roost--git-output task "merge-base" "--is-ancestor" base merged)
                  merged base)
              tip)))))

(defun roost-workbench--committed-diff (task)
  "Review a pinned local range without invoking Roost's look or open paths."
  (let* ((process-environment (append '("GIT_NO_LAZY_FETCH=1" "GIT_ALLOW_PROTOCOL="
                                        "GIT_OPTIONAL_LOCKS=0" "GIT_NO_REPLACE_OBJECTS=1")
                                      process-environment))
         (pair (roost-workbench--commits task))
         (range (concat (car pair) ".." (cdr pair)))
         (default-directory (file-name-as-directory (alist-get 'worktree task))))
    (when (equal (car pair) (cdr pair)) (user-error "No committed changes to review"))
    (unless (require 'magit nil t) (user-error "Committed diff requires Magit"))
    (when (magit-get-mode-buffer 'magit-diff-mode (list range))
      (user-error "This exact range is already open in a locked Magit buffer"))
    (let* ((origin (current-buffer))
           (windows (current-window-configuration))
           (key (list 'native (roost-workbench--native-id task) #'roost-workbench--committed-diff))
           (enable-dir-local-variables nil)
           (magit-save-repository-buffers nil)
           review done
           (magit-display-buffer-function
            (lambda (buffer)
              (setq review buffer)
              (switch-to-buffer buffer)
              (delete-other-windows)
              (rename-buffer (concat "magit-diff: " (alist-get 'branch task)) t)
              (setq-local process-environment process-environment)
              ;; Only navigation and folding, including at file and hunk text.
              (setq-local magit-file-section-map nil magit-hunk-section-map nil
                          magit-module-section-map nil magit-diff-visit-prefer-worktree nil
                          magit-diff-visit-previous-blob t)
              (setq-local magit-refresh-buffer-hook
                          (remq #'roost--magit-buffer-refreshed magit-refresh-buffer-hook))
              (use-local-map
               (define-keymap
                 :parent magit-section-mode-map
                 "j" #'magit-jump-to-diffstat-or-diff
                 "RET" (lambda ()
                         (interactive)
                         ;; Magit would open status on a submodule.
                         (when-let* ((file (magit-diff--file)))
                           (when (file-directory-p file) (user-error "Select a file"))
                           (magit-diff-visit-file)))
                 "g" #'magit-refresh-buffer
                 "q" (lambda ()
                       (interactive)
                       (kill-buffer review)
                       (when (buffer-live-p origin)
                         (set-window-configuration windows)
                         (with-current-buffer origin (roost-workbench--restore-focus key))))))
              (add-hook 'magit-refresh-buffer-hook
                        (lambda ()
                          (magit-set-header-line-format
                           (propertize (format "Committed  %.12s..%.12s    j jump   n/p move   q back"
                                               (car pair) (cdr pair))
                                       'help-echo range))) t t)
              (selected-window))))
      (unwind-protect
          (progn
            (magit-diff-setup-buffer range nil '("--stat" "--no-ext-diff" "--no-textconv")
                                     nil 'committed t)
            (setq done t))
        (unless done
          (when (buffer-live-p review) (kill-buffer review))
          (set-window-configuration windows))))))

(provide 'roost-workbench-review)
;;; roost-workbench-review.el ends here

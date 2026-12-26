;;; roost-workbench-bezel.el --- Optional styling for Workbench -*- lexical-binding: t; -*-
;; SPDX-License-Identifier: GPL-3.0-or-later
;;; Commentary:
;; In a Workbench buffer, run M-x roost-workbench-bezel-mode.  Use the
;; Bezel palette when available, or the current theme's faces otherwise.
;; No provider calls, rendering advice, global mode or key bindings.
;;; Code:

(require 'face-remap)
(require 'roost-workbench)

(declare-function bezel-chrome--color "bezel-chrome" (role))
(defvar bezel-sans-family)

(defvar-local roost-workbench-bezel--cookies nil)
(defvar-local roost-workbench-bezel--decorations nil)
(defvar-local roost-workbench-bezel--focus nil)
(defvar-local roost-workbench-bezel--appearance nil)
(defvar-local roost-workbench-bezel--tick nil)
(defvar-local roost-workbench-bezel--cursor nil)

(defun roost-workbench-bezel--color (role)
  "Keep the optional Bezel integration in one place."
  (if (featurep 'bezel-chrome)
      (bezel-chrome--color role)
    (pcase role
      ('bg (face-background 'default nil t))
      ('bar (face-background 'header-line nil t))
      ('wash (face-background 'highlight nil t))
      ('muted (face-foreground 'shadow nil t))
      ('accent (face-foreground 'link nil t))
      ('good (face-foreground 'success nil t))
      (_ (face-foreground 'default nil t)))))

(defun roost-workbench-bezel--type (size weight ink &optional paper)
  (append (if (boundp 'bezel-sans-family)
              (list :family bezel-sans-family)
            '(:inherit variable-pitch))
          (list :height size :weight weight
                :foreground (roost-workbench-bezel--color ink))
          (when paper (list :background (roost-workbench-bezel--color paper)))))

(defun roost-workbench-bezel--reset ()
  (mapc #'face-remap-remove-relative roost-workbench-bezel--cookies)
  (mapc #'delete-overlay roost-workbench-bezel--decorations)
  (when roost-workbench-bezel--focus
    (delete-overlay roost-workbench-bezel--focus))
  (setq roost-workbench-bezel--cookies nil
        roost-workbench-bezel--decorations nil
        roost-workbench-bezel--focus nil
        roost-workbench-bezel--appearance nil
        roost-workbench-bezel--tick nil))

(defun roost-workbench-bezel--faces ()
  (pcase-dolist (`(,face . ,spec)
                 '((default 130 normal fg bg)
                   (header-line 120 normal muted bar)
                   (roost-workbench-muted 115 normal muted)
                   (roost-workbench-heading 120 semi-bold muted)
                   (roost-workbench-selected 140 medium accent)
                   (roost-workbench-task 130 medium fg)))
    (push (face-remap-add-relative face (apply #'roost-workbench-bezel--type spec))
          roost-workbench-bezel--cookies))
  (push (face-remap-add-relative 'roost-workbench-selected :underline t)
        roost-workbench-bezel--cookies))

(defun roost-workbench-bezel--span (start end face)
  (when (< start end)
    (let ((overlay (make-overlay start end)))
      (overlay-put overlay 'face face)
      (push overlay roost-workbench-bezel--decorations))))

(defun roost-workbench-bezel--layout ()
  "Decorate the existing text and button boundaries once per snapshot."
  (mapc #'delete-overlay roost-workbench-bezel--decorations)
  (setq roost-workbench-bezel--decorations nil)
  (save-excursion
    (goto-char (point-min))
    (let* ((view (car roost-workbench--view))
           (title (memq view '(task initiative))))
      ;; Keep the tab strip the same height as the selected view changes.
      (roost-workbench-bezel--span (point) (line-end-position) '(:height 140 :weight medium))
      (forward-line 1)
      (while (not (eobp))
        (let* ((start (point)) (end (line-end-position))
               (face (get-text-property start 'face)))
          (cond
           ((eolp)
            (roost-workbench-bezel--span start (1+ start) '(:height 65)))
           ((and (eq face 'roost-workbench-heading) (or title (button-at start)))
            (let ((total (or (text-property-not-all start end 'roost-workbench-project-total nil)
                             end)))
              (roost-workbench-bezel--span
               start total (roost-workbench-bezel--type 160 'semi-bold 'fg))
              (roost-workbench-bezel--span
               total end (roost-workbench-bezel--type 160 'semi-bold 'muted)))
            (setq title nil)
            (when (eq view 'task)
              (forward-line 1)
              (roost-workbench-bezel--span (point) (line-end-position) 'roost-workbench-muted)))
           ((eq view 'projects)
            (let ((prop 'roost-workbench-state-count) (pos start) count)
              (while (setq count (text-property-not-all pos end prop nil))
                (setq pos (next-single-property-change count prop nil end))
                (roost-workbench-bezel--span
                 count pos (roost-workbench-bezel--type 115 'semi-bold 'fg)))))
           ;; Use the provider's explicit run state.  Never rank by order
           ;; or decorate the title or the separate availability notice.
           ((eq view 'task)
            (when-let* ((prop 'roost-workbench-artifact-state)
                        (meta (text-property-not-all start end prop nil))
                        (state (get-text-property meta prop)))
              (roost-workbench-bezel--span
               meta (next-single-property-change meta prop nil end)
               (roost-workbench-bezel--type
                120 'medium (pcase state
                              ("succeeded" 'good)
                              ("superseded" 'muted)
                              (_ 'accent))))))))
        (forward-line 1)))))

(defun roost-workbench-bezel--sync (&optional _window)
  "Follow theme, view and point without refreshing providers or moving point."
  (save-match-data
    (let ((appearance (list custom-enabled-themes (roost-workbench-bezel--color 'bg))))
      (unless (equal appearance roost-workbench-bezel--appearance)
        (roost-workbench-bezel--reset)
        (roost-workbench-bezel--faces)
        (setq roost-workbench-bezel--appearance appearance)))
    (unless (eq roost-workbench-bezel--tick (buffer-chars-modified-tick))
      (roost-workbench-bezel--layout)
      (setq roost-workbench-bezel--tick (buffer-chars-modified-tick)))
    (let ((button (button-at (point))))
      (if button
          (progn
            (unless roost-workbench-bezel--focus
              (setq roost-workbench-bezel--focus (make-overlay (point) (point)))
              (overlay-put roost-workbench-bezel--focus 'face
                           (list :background (roost-workbench-bezel--color 'wash))))
            (unless (and (equal (overlay-start roost-workbench-bezel--focus) (button-start button))
                         (equal (overlay-end roost-workbench-bezel--focus) (button-end button)))
              (move-overlay roost-workbench-bezel--focus (button-start button) (button-end button))))
        (when roost-workbench-bezel--focus
          (delete-overlay roost-workbench-bezel--focus)
          (setq roost-workbench-bezel--focus nil))))))

(defun roost-workbench-bezel--disable ()
  (remove-hook 'pre-redisplay-functions #'roost-workbench-bezel--sync t)
  (remove-hook 'change-major-mode-hook #'roost-workbench-bezel--disable t)
  (when (and roost-workbench-bezel--cursor (eq cursor-type 'bar))
    (if (eq roost-workbench-bezel--cursor 'local)
        (setq-local cursor-type t)
      (kill-local-variable 'cursor-type)))
  (setq roost-workbench-bezel--cursor nil)
  (roost-workbench-bezel--reset))

;;;###autoload
(define-minor-mode roost-workbench-bezel-mode
  "Style only the current Workbench, keeping its native text and actions."
  :lighter nil
  (if roost-workbench-bezel-mode
      (progn
        (unless (derived-mode-p 'roost-workbench-mode)
          (setq roost-workbench-bezel-mode nil)
          (user-error "Open a Workbench buffer first"))
        (require 'bezel-chrome nil t)
        (roost-workbench-bezel--sync)
        (when (and (display-graphic-p) (eq cursor-type t))
          (setq roost-workbench-bezel--cursor (if (local-variable-p 'cursor-type) 'local 'default))
          (setq-local cursor-type 'bar))
        (add-hook 'change-major-mode-hook #'roost-workbench-bezel--disable nil t)
        (add-hook 'pre-redisplay-functions #'roost-workbench-bezel--sync nil t))
    (roost-workbench-bezel--disable)))

(provide 'roost-workbench-bezel)
;;; roost-workbench-bezel.el ends here

;;; roost-workbench-demo.el --- Synthetic Workbench examples -*- lexical-binding: t; -*-
;; SPDX-License-Identifier: GPL-3.0-or-later
(require 'roost-workbench)
(defconst roost-workbench-demo--pipeline '(demo "evaluation")
  "An explicitly shared initiative ID across providers.")
(defun roost-workbench-demo--local ()
  (list
   (list :id '(demo-local "mac" "plan") :initiative roost-workbench-demo--pipeline
         :initiative-title "Reliable model evaluation" :title "Choose evaluation protocol"
         :source "Roost demo" :host "Mac" :state 'working
         :note "Collaborate on acceptance criteria before delegating the run."
         :runs '((:title "Interactive planning" :host "Mac")))
   (list :id '(demo-local "gpu" "loader") :initiative roost-workbench-demo--pipeline
         :initiative-title "Reliable model evaluation" :title "Validate the data loader"
         :source "Roost demo" :host "SSH GPU" :state 'attention
         :parent '(demo-local "mac" "plan")
         :note "Decision needed: use strict or lenient handling of missing metadata."
         :runs '((:title "Implement loader tests" :host "SSH GPU")))
   (list :id '(demo-local "gpu" "offer") :initiative roost-workbench-demo--pipeline
         :initiative-title "Reliable model evaluation" :title "Add a malformed-input fixture"
         :source "Roost demo" :host "SSH GPU" :state 'offer
         :parent '(demo-local "gpu" "loader")
         :note "An offered grandchild, not yet started.")
   (list :id '(demo-local "mac" "interface") :initiative '(demo "interface")
         :initiative-title "Engineering interface" :title "Make the diff easier to scan"
         :source "Roost demo" :host "Mac" :state 'review
         :artifacts '((:title "Branch diff" :kind "PR"))
         :runs '((:title "Implement spacing" :host "Mac")))
   (list :id '(demo-local "mac" "baseline") :initiative '(demo "interface")
         :initiative-title "Engineering interface" :title "Capture the current interface"
         :source "Roost demo" :host "Mac" :state 'done)))
(defun roost-workbench-demo--factory ()
  (list
   (list :id '(demo-cloud "factory" "run-27") :initiative roost-workbench-demo--pipeline
         :initiative-title "Reliable model evaluation" :title "Evaluate the candidate"
         :source "Factory demo" :host "AWS" :state 'review
         :parent '(demo-local "gpu" "loader")
         :note "Two attempts; the agent produced a report with the final result."
         :runs '((:title "First attempt: fixture correction" :host "AWS")
                 (:title "Completed: evaluation" :host "AWS"))
         :artifacts '((:title "Evaluation report" :kind "HTML")
                      (:title "Evaluation report" :kind "PDF")
                      (:title "Experiment metrics" :kind "MLflow")
                      (:title "Original session" :kind "Session")))
   (list :id '(demo-cloud "factory" "run-28") :initiative roost-workbench-demo--pipeline
         :initiative-title "Reliable model evaluation" :title "Repeat across seeds"
         :source "Factory demo" :host "AWS" :state 'working
         :parent '(demo-cloud "factory" "run-27")
         :runs '((:title "Independent reproducibility run" :host "AWS")))))
;;;###autoload
(defun roost-workbench-demo ()
  "Open synthetic examples. No live tasks, accounts, URLs or data are used."
  (interactive)
  (roost-workbench-open
   '((demo-local . roost-workbench-demo--local)
     (demo-cloud . roost-workbench-demo--factory))
   "Synthetic demonstration · no live tasks or external connections"))
(defvar-local roost-workbench-demo--handoff-stage 0
  "Explicit stage of the synthetic handoff, local to this demo buffer.")

(defun roost-workbench-demo--handoff-provider ()
  "One synthetic outcome, with an explicit identity across four snapshots."
  (let* ((stage roost-workbench-demo--handoff-stage)
         (planning (list :id "planning" :title "Agree on acceptance criteria" :host "Mac"
                         :state (if (= stage 0) "needs you" "complete")))
         (attempt-one (list :id "attempt-1" :title "Initial evaluation" :host "AWS"
                            :state (if (= stage 1) "running" "superseded")))
         (attempt-two (list :id "attempt-2" :title "Retry with corrected fixture" :host "AWS"
                            :state (if (= stage 2) "running" "succeeded"))))
    (list
     (list :id '(demo-handoff "evaluation-outcome") :initiative '(demo "handoff")
           :initiative-title "Reliable model evaluation"
           :title "Evaluate candidate against baseline"
           :source (if (= stage 0) "Roost demo" "Factory demo")
           :host (if (= stage 0) "Mac" "AWS")
           :state (nth stage '(attention working working review))
           :note (nth stage '("Decision needed: agree on an acceptance criterion."
                              "Criterion agreed. Evaluation is running independently."
                              "Initial attempt superseded. The retry is running."
                              "Retry succeeded. Review the matching report renditions."))
           :runs (append (list planning)
                         (when (>= stage 1) (list attempt-one))
                         (when (>= stage 2) (list attempt-two)))
           :artifacts (append
                       (when (= stage 3)
                         '((:title "Evaluation report" :kind "HTML"
                            :run-id "attempt-2" :revision "r2")
                           (:title "Evaluation report" :kind "PDF"
                            :run-id "attempt-2" :revision "r2")))
                       (when (>= stage 2)
                         '((:title "Evaluation report" :kind "HTML"
                            :run-id "attempt-1" :revision "r1"))))))))

(defun roost-workbench-demo-next-stage ()
  "Advance only this simulated handoff; never start or approve real work."
  (interactive)
  (unless (eq (cdr (assq 'demo-handoff roost-workbench--providers))
              'roost-workbench-demo--handoff-provider)
    (user-error "Not in the synthetic handoff demo"))
  (when (>= roost-workbench-demo--handoff-stage 3)
    (user-error "Review is the final simulated stage"))
  (cl-incf roost-workbench-demo--handoff-stage)
  (roost-workbench-refresh))

;;;###autoload
(defun roost-workbench-demo-handoff ()
  "Open a simulated planning-to-review handoff. Press s to advance stages."
  (interactive)
  (let ((buffer (roost-workbench-open
                 '((demo-handoff . roost-workbench-demo--handoff-provider))
                 "Synthetic handoff · s advances the example; no real execution")))
    (with-current-buffer buffer
      (use-local-map (copy-keymap (current-local-map)))
      (local-set-key (kbd "s") #'roost-workbench-demo-next-stage))
    buffer))

(provide 'roost-workbench-demo)
;;; roost-workbench-demo.el ends here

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
(provide 'roost-workbench-demo)
;;; roost-workbench-demo.el ends here

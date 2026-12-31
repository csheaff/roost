---------------------------- MODULE CachedBrief ----------------------------
(* The brief in roost--cache-task. CachedTasks checks which replies make  *)
(* it to this merge. Here, allow any sequence of records for one task,    *)
(* even a newer brief in a record with an older status, and vice versa.   *)
(* Replies dropped or refused do not enter this merge.                    *)
EXTENDS Naturals

CONSTANT Break
VARIABLES cache, highVer, highBrief
vars == <<cache, highVer, highBrief>>

(* update_hook can mark a complete brief missed without moving its date.  *)
(* A later complete brief clears the mark. Either can leave updatedAt     *)
(* alone. Dates count from one, with zero for no brief.                   *)
Empty == [at |-> 0, missed |-> FALSE]
Briefs == {Empty} \cup [at : 1..2, missed : BOOLEAN]
Replies == [ver : 1..2, standing : Briefs]

(* roost--newer-standing, comparing the two original records. *)
NewerStanding(old, new) ==
  IF old.at > new.at
     \/ (old.at = new.at /\ old.missed /\ Break # "LoseMissed")
  THEN old ELSE new

(* roost--newer-events chooses the record whose status to use. The brief *)
(* is chosen separately, even if that discards the rest of the reply.   *)
CacheTask(old, rec) ==
  LET merged == IF old.ver > rec.ver THEN old ELSE rec
      incoming == IF Break = "EventsFirst" THEN merged ELSE rec
  IN IF Break = "NoNewerStanding" THEN merged
     ELSE [merged EXCEPT !.standing = NewerStanding(old.standing, incoming.standing)]

(* Independent check of the result against all replies received so far. *)
Rank(b) == 2 * b.at + (IF b.missed THEN 1 ELSE 0)
Max(a, b) == IF a > b THEN a ELSE b

Receive(r) ==
  /\ cache' = CacheTask(cache, r)
  /\ highVer' = Max(highVer, r.ver)
  /\ highBrief' = Max(highBrief, Rank(r.standing))

Init ==
  /\ cache = [ver |-> 0, standing |-> Empty]
  /\ highVer = 0 /\ highBrief = 0

Next == \E r \in Replies : Receive(r)
Spec == Init /\ [][Next]_vars

NoRollback == cache.ver = highVer
NoStandingRollback == Rank(cache.standing) = highBrief
=============================================================================

import Std

/- Finite wave refinement. Time, the number of contexts, fan-out and
   execution length have no fixed bound. Jobs can encode arbitrary payloads.
   Only the owner state and the event are visible to a handler. -/
namespace Causality

structure Job where
  ctx : Nat
  payload : Nat

abbrev Batch := List (Nat × Job)  -- relative delays in emission order
abbrev Queue := Nat → List Job    -- FIFO within each tick
abbrev Boxes := Nat → List Batch  -- one batch per parent, even when empty
variable {S : Type}
abbrev Handler (S : Type) := Nat → Job → S → S × Batch

structure Local (S : Type) where
  value : S
  history : List (Nat × Job × Batch)

abbrev World (S : Type) := Nat → Local S

def fire (f : Handler S) (t : Nat) (e : Job) (w : World S) : World S × Batch :=
  let result := f t e (w e.ctx).value
  let cell : Local S := ⟨result.1, (t, e, result.2) :: (w e.ctx).history⟩
  (fun c => if c = e.ctx then cell else w c, result.2)

-- Workers run in any order preserving the projection at each context.
def execute (f : Handler S) (t : Nat) : List Job → World S → World S × Boxes
  | [], w => (w, fun _ => [])
  | e :: rest, w =>
    let result := fire f t e w
    let tail := execute f t rest result.1
    (tail.1, fun c => if c = e.ctx then result.2 :: tail.2 c else tail.2 c)

def project (c : Nat) (jobs : List Job) := jobs.filter fun e => e.ctx == c

def localRun (f : Handler S) (t : Nat) : List Job → Local S → Local S × List Batch
  | [], x => (x, [])
  | e :: rest, x =>
    let r := f t e x.value
    let tail := localRun f t rest ⟨r.1, (t, e, r.2) :: x.history⟩
    (tail.1, r.2 :: tail.2)

theorem projection (f : Handler S) (t c : Nat) (xs : List Job) (w : World S) :
    ((execute f t xs w).1 c, (execute f t xs w).2 c) =
      localRun f t (project c xs) (w c) := by
  induction xs generalizing w with
  | nil => rfl
  | cons e rest ih =>
    have h := ih (fire f t e w).1
    by_cases eq : e.ctx = c
    · subst c
      simp [execute, project, localRun, fire] at h ⊢
      exact ⟨congrArg Prod.fst h, congrArg Prod.snd h⟩
    · simpa [execute, project, fire, eq, Ne.symm eq] using h

theorem reorder (f : Handler S) (t : Nat) (xs ys : List Job) (w : World S)
    (legal : ∀ c, project c ys = project c xs) :
    execute f t ys w = execute f t xs w := by
  have h (c : Nat) : ((execute f t ys w).1 c, (execute f t ys w).2 c) =
      ((execute f t xs w).1 c, (execute f t xs w).2 c) := by
    rw [projection, projection, legal]
  exact Prod.ext (funext fun c => congrArg Prod.fst (h c))
                 (funext fun c => congrArg Prod.snd (h c))

-- Read the next batch for each parent in frozen registration order.
def gather : List Job → Boxes → Batch
  | [], _ => []
  | e :: rest, b =>
    ((b e.ctx).headD []) ++ gather rest (fun c => if c = e.ctx then (b c).drop 1 else b c)

def serial (f : Handler S) (t : Nat) : List Job → World S → World S × Batch
  | [], w => (w, [])
  | e :: rest, w =>
    let r := fire f t e w
    let tail := serial f t rest r.1
    (tail.1, r.2 ++ tail.2)

theorem admission (f : Handler S) (t : Nat) (xs : List Job) (w : World S) :
    ((execute f t xs w).1, gather xs (execute f t xs w).2) = serial f t xs w := by
  induction xs generalizing w with
  | nil => rfl
  | cons e rest ih =>
    let b := (execute f t rest (fire f t e w).1).2
    have pop : (fun c => if c = e.ctx then
        (if c = e.ctx then (fire f t e w).2 :: b c else b c).drop 1
        else (if c = e.ctx then (fire f t e w).2 :: b c else b c)) = b := by
      funext c
      by_cases h : c = e.ctx <;> simp [h]
    simp only [execute, gather, serial, ← ih]
    rw [pop]
    simp [b]

-- Adding a batch appends to the back of each bucket. The delay is
-- nonnegative, including zero. No child can preempt a frozen sibling.
def add (t : Nat) (q : Queue) (b : Batch) : Queue :=
  fun u => q u ++ (b.filterMap fun p => if t + p.1 = u then some p.2 else none)

def front (t : Nat) (xs : List Job) (q : Queue) : Queue :=
  fun u => if t = u then xs ++ q u else q u

def Lower (t : Nat) (q : Queue) := ∀ u, u < t → q u = []

theorem lowerAdd {t : Nat} {q : Queue} (l : Lower t q) (b : Batch) : Lower t (add t q b) := by
  intro u lt
  have ne (p : Nat × Job) : t + p.1 ≠ u := by omega
  simp [add, l u lt, ne]

theorem frontAdd (t : Nat) (xs : List Job) (q : Queue) (b : Batch) :
    add t (front t xs q) b = front t xs (add t q b) := by
  funext u
  by_cases h : t = u <;> simp [front, add, h, List.append_assoc]

theorem addAppend (t : Nat) (q : Queue) (a b : Batch) :
    add t (add t q a) b = add t q (a ++ b) := by
  funext u
  simp [add, List.append_assoc]

abbrev Config (S : Type) := World S × Queue

-- The serial machine pops ONE FIFO head and appends its children immediately.
inductive Steps (f : Handler S) : Config S → Config S → Prop
  | refl (a) : Steps f a a
  | step {t : Nat} {w : World S} {q : Queue} {e : Job} {last : Config S}
      (low : Lower t q)
      (tail : Steps f ((fire f t e w).1, add t q (fire f t e w).2) last) :
      Steps f (w, front t [e] q) last

theorem stepsTrans {f : Handler S} {a b d : Config S} (ab : Steps f a b) (bd : Steps f b d) :
    Steps f a d := by
  induction ab with
  | refl => exact bd
  | step h _ ih => exact .step h (ih bd)

theorem serialSteps (f : Handler S) (t : Nat) (xs : List Job) (w : World S)
    (q : Queue) (low : Lower t q) :
    Steps f (w, front t xs q) ((serial f t xs w).1, add t q (serial f t xs w).2) := by
  induction xs generalizing w q with
  | nil =>
    have a : front t [] q = q := by funext u; simp [front]
    have b : add t q [] = q := by funext u; simp [add]
    simp only [serial, a, b]
    exact .refl _
  | cons e xs ih =>
    have a : front t (e::xs) q = front t [e] (front t xs q) := by
      funext u
      by_cases h : t = u <;> simp [front, h]
    rw [a]
    apply Steps.step
    · intro u lt
      simp [front, Nat.ne_of_gt lt, low u lt]
    · rw [frontAdd]
      have h := ih (fire f t e w).1 (add t q (fire f t e w).2) (lowerAdd low _)
      rw [addAppend] at h
      exact h

-- Every committed distributed wave has an earliest tick, freezes the
-- entire bucket, and visits the same per-context sequences. Work consumed
-- by unsuccessful delivery attempts is invisible at this abstraction.
def clear (q : Queue) (t : Nat) : Queue := fun u => if t = u then [] else q u

def commit (f : Handler S) (w : World S) (q : Queue) (t : Nat) (visit : List Job) : Config S :=
  let r := execute f t visit w
  (r.1, add t (clear q t) (gather (q t) r.2))

inductive Waves (f : Handler S) : Config S → Config S → Prop
  | refl (a) : Waves f a a
  | wave {t : Nat} {w : World S} {q : Queue} {visit : List Job} {last : Config S}
      (low : Lower t q) (live : q t ≠ [])
      (legal : ∀ c, project c visit = project c (q t))
      (tail : Waves f (commit f w q t visit) last) : Waves f (w,q) last

theorem oneWave {f : Handler S} {w : World S} {q : Queue} {t : Nat} {visit : List Job}
    (low : Lower t q) (legal : ∀ c, project c visit = project c (q t)) :
    Steps f (w,q) (commit f w q t visit) := by
  have h : Lower t (clear q t) := by
    intro u lt
    simp [clear, low u lt]
  have restore : front t (q t) (clear q t) = q := by
    funext u
    by_cases eq : t = u <;> simp [front, clear, eq]
  have serialRun := serialSteps f t (q t) w (clear q t) h
  rw [restore, ← admission] at serialRun
  unfold commit
  rw [reorder f t (q t) visit w legal]
  exact serialRun

theorem finiteRefinement {f : Handler S} {initial final : Config S}
    (h : Waves f initial final) : Steps f initial final := by
  induction h with
  | refl => exact .refl _
  | wave low _ legal _ ih => exact stepsTrans (oneWave low legal) ih

def Empty (z : Config S) := ∀ t, z.2 t = []

theorem headUnique {t u : Nat} {e d : Job} {q r : Queue}
    (l : Lower t q) (m : Lower u r) (h : front t [e] q = front u [d] r) :
    t = u ∧ e = d ∧ q = r := by
  have eq : t = u := by
    rcases Nat.lt_trichotomy t u with lt | eq | gt
    · have bad := congrFun h t
      simp [front, Nat.ne_of_gt lt, m t lt] at bad
    · exact eq
    · have bad := congrFun h u
      simp [front, Nat.ne_of_gt gt, l u gt] at bad
  subst u
  have same := congrFun h t
  simp [front] at same
  refine ⟨rfl, same.1, ?_⟩
  funext v
  by_cases hv : t = v
  · exact hv ▸ same.2
  · simpa [front, hv] using congrFun h v

theorem serialUnique {f : Handler S} {a b d : Config S}
    (h : Steps f a b) (k : Steps f a d) (eb : Empty b) (ed : Empty d) : b = d := by
  induction h with
  | refl =>
    cases k with
    | refl => rfl
    | @step t _ _ _ _ _ _ => have bad := eb t; simp [front] at bad
  | @step t w q e last low tail ih =>
    generalize he : (w, front t [e] q) = start at k
    cases k with
    | refl => rw [← he] at ed; have bad := ed t; simp [front] at bad
    | @step u v r d _ low' tail' =>
      obtain ⟨rfl, hq⟩ := Prod.mk.inj he
      obtain ⟨rfl, rfl, rfl⟩ := headUnique low low' hq
      exact ih tail' eb

-- Equality includes every context's complete ordered input/output history.
theorem finiteEquivalence {f : Handler S} {start distributed reference : Config S}
    (run : Waves f start distributed) (oracle : Steps f start reference)
    (done : Empty distributed) (complete : Empty reference) : distributed = reference :=
  serialUnique (finiteRefinement run) oracle done complete

-- Acc uses the successor as the first argument. A terminating serial
-- computation has a well-founded step relation from its initial state.
inductive Next (f : Handler S) : Config S → Config S → Prop
  | pop {t : Nat} {w : World S} {q : Queue} {e : Job} (low : Lower t q) :
      Next f ((fire f t e w).1, add t q (fire f t e w).2) (w, front t [e] q)

theorem serialAccessible {f : Handler S} {a b : Config S}
    (run : Steps f a b) (done : Empty b) : Acc (Next f) a := by
  induction run with
  | refl =>
    constructor
    intro y h
    cases h with
    | @pop t => have bad := done t; simp [front] at bad
  | @step t w q e last low _ ih =>
    constructor
    intro y h
    generalize he : (w, front t [e] q) = start at h
    cases h with
    | @pop u v r d low' =>
      obtain ⟨rfl, hq⟩ := Prod.mk.inj he
      obtain ⟨rfl, rfl, rfl⟩ := headUnique low low' hq
      exact ih done

theorem extendPop {f : Handler S} {a b c : Config S}
    (h : Steps f b c) (first : Next f b a) : Relation.TransGen (Next f) c a := by
  induction h generalizing a with
  | refl => exact .single first
  | step low _ ih => exact .tail (ih (.pop low)) first

inductive Grant (f : Handler S) : Config S → Config S → Prop
  | grant {t : Nat} {w : World S} {q : Queue} {visit : List Job}
      (low : Lower t q) (live : q t ≠ []) (legal : ∀ c, project c visit = project c (q t)) :
      Grant f (commit f w q t visit) (w,q)

-- At least one real serial pop, even when all children have zero delay.
theorem productive {f : Handler S} {a b : Config S} (h : Grant f b a) :
    Relation.TransGen (Next f) b a := by
  cases h with
  | @grant t w q visit low live legal =>
    have l : Lower t (clear q t) := by intro u lt; simp [clear, low u lt]
    have split : front t (q t) (clear q t) = q := by
      funext u
      by_cases eq : t = u <;> simp [front, clear, eq]
    unfold commit
    rw [reorder f t (q t) visit w legal]
    have adm := admission f t (q t) w
    have fst := congrArg Prod.fst adm
    have snd := congrArg Prod.snd adm
    simp only at fst snd
    simp only [fst, snd]
    cases hx : q t with
    | nil => exact (live hx).elim
    | cons e xs =>
      rw [hx] at split
      have a : q = front t [e] (front t xs (clear q t)) := by
        refine split.symm.trans ?_
        funext u
        by_cases eq : t = u <;> simp [front, clear, eq]
      have hlow : Lower t (front t xs (clear q t)) := by
        intro u lt
        simp [front, Nat.ne_of_gt lt, l u lt]
      have tail := serialSteps f t xs (fire f t e w).1
        (add t (clear q t) (fire f t e w).2) (lowerAdd l _)
      rw [addAppend, ← frontAdd] at tail
      have step := extendPop tail (Next.pop hlow)
      rw [← a] at step
      exact step

-- No infinite sequence of successful grants if the serial execution
-- drains. This makes no fairness claim about an unresponsive transport.
theorem finiteProgress {f : Handler S} {a b : Config S}
    (run : Steps f a b) (done : Empty b) : Acc (Grant f) a := by
  have wf := (serialAccessible run done).transGen
  clear run done
  induction wf with
  | intro x _ ih => exact .intro x (fun y h => ih y (productive h))

-- A nonempty abstract queue always admits a grant. Taking the frozen
-- order itself witnesses eligibility, even if all events share one owner.
theorem enabled {f : Handler S} {w : World S} {q : Queue} (t : Nat) (live : q t ≠ []) :
    ∃ y, Grant f y (w,q) := by
  induction t using Nat.strongRecOn with
  | ind t ih =>
    by_cases low : Lower t q
    · exact ⟨_, .grant (visit := q t) low live (fun _ => rfl)⟩
    · apply Classical.byContradiction
      intro blocked
      apply low
      intro u lt
      apply Classical.byContradiction
      intro pending
      exact blocked (ih u lt pending)

theorem maximalEquivalence {f : Handler S} {start distributed reference : Config S}
    (run : Waves f start distributed) (oracle : Steps f start reference)
    (maximal : ∀ y, ¬ Grant f y distributed) (complete : Empty reference) :
    distributed = reference := by
  apply finiteEquivalence run oracle _ complete
  intro t
  apply Classical.byContradiction
  intro live
  obtain ⟨y, grant⟩ := enabled (f := f) (w := distributed.1) (q := distributed.2) t live
  exact maximal y grant

#print axioms maximalEquivalence
#print axioms finiteProgress

#print axioms finiteEquivalence
end Causality

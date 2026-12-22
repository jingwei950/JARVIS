# JARVIS voice

How a spoken conversation with JARVIS works, whichever model answers.

## Language

**Turn**:
One thing the user says, from their first word until JARVIS decides they have finished.
_Avoid_: Request, utterance

**Reply**:
What JARVIS says in answer to a **Turn**.
_Avoid_: Response, output

**Action**:
Something JARVIS does as part of a **Turn**, such as switching off a light.
_Avoid_: Command, task

**Job**:
Long work handed to Hermes or Claude that carries on after the **Reply** ends.
_Avoid_: Task, run

**Interrupt**:
To cut a **Reply** short. It never stops an **Action** or a **Job**.
_Avoid_: Cancel, stop

**Cancel**:
To stop an **Action** or a **Job** that is still running, by asking for it clearly.
_Avoid_: Interrupt

**Talking over**:
**Interrupting** by speaking while JARVIS speaks, with no key pressed.
_Avoid_: Barge-in

**Softening**:
Lowering JARVIS's voice while it works out whether the user is really **Talking over** it.
_Avoid_: Ducking, fading

**False stop**:
A sound that is not a **Turn**, such as a cough or an "mm-hm", mistaken for **Talking over**.
_Avoid_: False positive

**Waiting line**:
A short recorded sentence that fills the silence before a slow **Reply**.
_Avoid_: Acknowledgement, filler

**Open mic**:
Talking without holding a key, where JARVIS decides when the **Turn** has ended.
_Avoid_: Hands-free, auto mode

**Push-to-talk**:
Talking while holding a key, where letting go ends the **Turn**.
_Avoid_: PTT

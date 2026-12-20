# Kuberis: working rules

Kuberis v2 is built from docs/SPEC_V2.md, one set at a time. These rules apply to every set.

- Spec first: every set has a "Done when" line. No line, no code.
- Build before tests: get the feature working end to end, then test it.
- At most 20 tests per set (the set's own budget in the spec wins if it is lower).
- Read only the files the set names. Don't scan the whole repo, data files or build output.
- Stop after two failed tries on the same problem and report what you tried.
- Every correction becomes one line in LESSONS.md.
- Exact numbers come from running code. If you didn't run it, say so.
- One issue, one branch (set-N-name), one PR with "Closes #N" per set. Never merge; the owner merges.
- Never call the model with the owner's key from a cloud or CI run. Sets that need Groq list the exact commands for the owner's laptop in the PR.

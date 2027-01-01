# When the function stays the same but the answer changes

[Architecture](architecture.md) · [Research plan](research.md)

This is a proposed test fixture. The question is what value the source declares, irrespective of runtime overrides.

In settings.py the declaration is `HOURS = 24`. In session.py the first line imports HOURS from settings and the second declares `TTL = HOURS * 3600`. The initial answer is 86,400 seconds.

```mermaid
flowchart TD
    A[Agent asks for session.TTL] --> B[Read engine resolves the symbol]
    B --> C{Stored claim?}
    C -->|No| D[Trace the import and expression]
    C -->|Yes| E[Revalidation engine checks both sources]
    E -->|Inputs changed| D
    E -->|Evidence current| F[Return value and evidence]
    D --> G{Supported expression?}
    G -->|Yes| H[Knowledge engine saves claim and inputs]
    H --> F
    G -->|No| I[Return unknown with relevant source]
```

## What the store needs

Keep the workspace ID, symbol, static expression, ordered input values, verifier version and result. Link the claim to each file digest and line range. Store dependency edges from input to consumer so a change in settings reaches session.TTL. Recheck the source snapshot before publishing an answer. Refresh changed evidence even when arithmetic stays the same.

## Independent edits to replay

| Edit from the original | Required answer | What to check |
|---|---|---|
| Restart with no edits | 86,400 | Reuse survives a process restart |
| Insert a comment above HOURS | 86,400 | Evidence moves to the correct line |
| Set HOURS to 12 | 43,200 | Unchanged session.py still gets a new result |
| Replace 24 with 12 + 12 | 86,400 | Refresh upstream evidence without repeating downstream arithmetic |
| Remove HOURS | Unknown | Never present 86,400 as current |
| Read HOURS from an environment variable | Unknown | Show the expression without executing project code |

For every case compare the answer to an independent expected value and a fresh run. Count file reads, parses, evaluations, response size and wrong answers separately. A database hit alone says nothing about model costs.

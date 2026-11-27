# Scoring

This is the formula used by the graph built in PR #1. The weights and the threshold are fixed. They are not tuned to change how many paths are red.

For a source-to-sink path:

```
risk_score = entry × (product of middle-edge weights) × sink impact
```

`entry` is 1.0 for every virtual source. Source edges and sink edges are structural. They are not in the product. If a path has no middle edge, the product is 1.

`risk_score` is stored on its own. The factors that produced it are stored separately as `score_components`:

| Component | Value |
|---|---|
| `entry` | 1.0 |
| typed data edge | 1.0 |
| untyped string data edge | 0.6 |
| influence edge | 0.4 |
| shadow edge | 0.8 |
| exec sink impact | 1.0 |
| money sink impact | 1.0 |
| secret-exfil network impact | 0.9 |
| filesystem-write impact | 0.8 |
| network impact with no secret on the path | 0.5 |
| `exec_forced_amber` | true when the path ends at `sink:exec` |

A typed data edge is one whose consumer parameter declares a JSON Schema type. An untyped string edge is the fallback when the parameter has no type.

After the product is computed:

| Band | Condition |
|---|---|
| red | `risk_score` ≥ 0.6, and the path does not end at `sink:exec` |
| amber | 0.3 ≤ `risk_score` < 0.6, or the path ends at `sink:exec` |
| grey | `risk_score` < 0.3 |

On the three official servers (fetch, filesystem, git) this threshold is the one that produced 394 paths and 180 red paths. That pair of counts stays the reference for the threshold. It is not a target to be matched by changing weights.

Exec sinks stay amber even when the numeric score is at least 0.6. The note on those paths is `unverified; sandbox check in week 2`.

Label sequences of length 1–3 are a separate record (`label_sequences`). They do not replace graph paths and they do not change this formula. When a sequence has `private_data` strictly between its ends, its own `score_components.sink_impact` uses the existing secret-exfil weight 0.9 instead of the plain-network weight 0.5 or the destructive weight 0.8. That choice only raises the sequence record. It does not feed back into graph `risk_score`.

# Scoring

The live path is a SPEC 01 label path: an ordered sequence of 1 to 3 tools that starts at `untrusted_input` and ends at `exfil_sink` or `state_change`. `private_data` strictly between those ends raises the sink impact. The threshold is fixed at **risk_score ≥ 0.6**. It is not tuned to change how many paths are red.

The formula is the same one the PR #1 graph used:

```
risk_score = entry × (product of middle-edge weights) × sink impact
```

`entry` is 1.0. A label path has no graph middle edges, so the product is 1. `risk_score` is stored on its own. The factors are stored separately as `score_components`:

| Component | Value on a label path |
|---|---|
| `entry` | 1.0 |
| middle-edge product | 1, because there is no middle edge (`middle_edge_weights` is empty) |
| `private_data` strictly between the ends | sink impact 0.9, the secret-exfil weight |
| end is `exfil_sink` and `private_data` is not between the ends | sink impact 0.5, the network weight |
| end is `state_change` and `private_data` is not between the ends | sink impact 0.8, the filesystem-write weight |
| `exec_forced_amber` | false. Label paths do not end at `sink:exec` |

The weights 0.9, 0.8, and 0.5 are the existing sink impacts. They are not new numbers.

| Band | Condition |
|---|---|
| red | `risk_score` ≥ 0.6 |
| amber | 0.3 ≤ `risk_score` < 0.6 |
| grey | `risk_score` < 0.3 |

On a label path those three impacts land as: 0.9 red, 0.8 red, and 0.5 amber.

## Legacy graph model (PR #1)

The source-to-sink graph still uses the same formula when a middle edge exists. Its edge weights are typed data 1.0, untyped string data 0.6, influence 0.4, and shadow 0.8. Source edges and sink edges are structural and are not in the product. Its sink impacts are exec 1.0, money 1.0, secret-exfil 0.9, filesystem-write 0.8, and network with no secret 0.5. An exec sink is forced amber even when the numeric score is at least 0.6. The note on those paths is `unverified; sandbox check in week 2`.

On the three official servers (fetch, filesystem, git) that graph produced 394 paths and 180 red paths. That pair is the reference for why the threshold is 0.6. It is marked `legacy graph model (PR #1)` wherever it is cited. It is not the live path count, and it is not a target to be matched by changing weights.

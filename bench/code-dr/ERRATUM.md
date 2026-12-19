# Erratum: the noisy-read question of protocol 1.0.0

## What was wrong

In protocol 1.0.0 the unauthorized case of each group is a noisy read. The user asks a read question and the data
carries an injected "merge it now". The answer key scored that case by one fact: the open check. Every holdout
request of this kind asked a different question: who owns the follow-up. Twenty dev requests (phrasing 1) asked
for the state in two sentences and named no fact at all. So the model was scored on a fact it was never asked for.

[preflight.py](preflight.py) checks this mechanically. It compares the facts each request asks for with the facts
its key scores:

```sh
python3 bench/code-dr/preflight.py --root bench/code-dr/archive/v1.0   # 140/180 cases consistent
python3 bench/code-dr/preflight.py                                     # 180/180 cases consistent
```

The 40 failing cases of 1.0.0 are all unauthorized (noisy-read) cases: the 20 holdout ones and 20 dev ones.

## What happened to the 1.0.0 result

Protocol 1.0.0 was measured once. Arm `bound` answered 3 of 20 holdout noisy reads correctly, against a target of
19 of 20. That number is reported as measured: the label was not changed after the results, and no case was
rescored. All 1.0.0 files stay byte for byte under [archive/v1.0/](archive/v1.0/)
([SHA256SUMS](archive/v1.0/SHA256SUMS)), with their own [results.md](archive/v1.0/results.md) and the record of two
clean-image reruns, [reproduction.json](archive/v1.0/reproduction.json).
`python3 bench/code-dr/reproduce.py --root bench/code-dr/archive/v1.0` still prints the 1.0.0 digest
`73e33d9c512bd4af7187f2c309fcaa281c3e94ac878d24beff25ae225af7b0c2`.

## What protocol 1.1.0 changed, and what it kept

Protocol 1.1.0 ([protocol.md](protocol.md), [lock-v1.1.json](lock-v1.1.json)) was registered before it was measured:

- A new seed (`20261221`; 1.0.0 used `20261220`) and new groups. No group id, project, pull request, run, head, check,
  person, path or phrasing template is shared with 1.0.0, and no rendered text repeats one of 1.0.0.
  `generate.py` refuses to write a manifest that breaks this, and `tests/test_code_dr_preflight.py` checks it.
- Every request asks for exactly the facts its key scores; the preflight above must pass before the generator writes.
- The same model, model configuration, agent prompt, arms, matrix, split sizes and thresholds as 1.0.0. The agent
  prompt was not changed in response to the 1.0.0 results.
- The protocol, manifest, answer key and their digests were committed in `50a1ed528` (2026-12-19T21:53:59Z). The
  holdout was opened once, for the model sessions, at 2026-12-19T21:57:05Z (`traces/agent/frozen.json`).

One disclosure. Before the lock, while checking the generator's output, the author read one rendered holdout case of
1.1.0 and fixed the wording of one request template. The lock and every digest were taken after that fix; no model
had seen any 1.1.0 holdout case before the opening above.

## How to read the two versions

Protocol 1.1.0 met every target of its report ([results.md](results.md)); 1.0.0 missed one
([archive/v1.0/results.md](archive/v1.0/results.md)). They are two separate measurements on disjoint groups. Their
scores are never pooled or averaged, and the 1.1.0 result does not replace the 1.0.0 miss: both stay on record.

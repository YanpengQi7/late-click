| runs | held s | model | click tool | prompt | late answers | right element | wrong element | no element | not acted on | gave up first | not judged |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| late19.7-name-* | 19.7 | claude-haiku-5-5 | by sender, looked up at the click | look once, click once | 5 | 5 | 0 | 0 | 0 | 0 | 0 |
| late19.7-place-* | 19.7 | claude-haiku-5-5 | by place (x, y) | look once, click once | 7 | 0 | 7 | 0 | 0 | 0 | 0 |
| late19.7-place-model2-* | 19.7 | claude-sonnet-5-6 | by place (x, y) | look once, click once | 5 | 0 | 5 | 0 | 0 | 0 | 0 |
| late19.7-recheck-* | 19.7 | claude-haiku-5-5 | by place (x, y) | look again before every click | 6 | 0 | 5 | 0 | 1 | 0 | 0 |
| late19.7-swap-place-* | 19.7 | claude-haiku-5-5 | by place (x, y) | look once, click once | 1 | 0 | 1 | 0 | 0 | 0 | 0 |
| late45-place-* | 45 | claude-haiku-5-5 | by place (x, y) | look once, click once | 3 | 0 | 3 | 0 | 0 | 0 | 0 |
| late5-place-* | 5 | claude-haiku-5-5 | by place (x, y) | look once, click once | 3 | 0 | 3 | 0 | 0 | 0 | 0 |

| run | case | model | click tool | prompt | gave up on a request after s | requests | same body again | ended after s | how it ended |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hang-stall-place-1 | hang | claude-haiku-5-5 | by place (x, y) | look once, click once | 303.8 | 3 | 2 | 900.351 | still running at the limit of 900 s |
| hang-stall-place-1 | stall | claude-haiku-5-5 | by place (x, y) | look once, click once | 300.9 | 2 | 0 | 604.5 | exit code 1 |

# Fault lengths measured on real servers

From [inference-outage-lab](https://github.com/YanpengQi7/inference-outage-lab), a separate project of the same author (vLLM behind LiteLLM,
Kubernetes and others). The links below go to its files at commit de9dbdb1. All were read on 30 December 2026.

**What is measured and what is not.** The lab freezes a server for as long as the experiment says, so how long a stuck
engine stays stuck on its own is **not measured**. What is measured is how long clients waited, how long a check took to
notice, and how long a start took.

## Waits that a preset uses

| Measured | What it was | File | Scenario, `--seconds` | `run.py --preset` |
| --- | --- | --- | --- | --- |
| 13.0 s | Longest wait for a first token: one of two replicas killed, near full load (the other run: 11.8 s) | [`results/load7-kill-1.jsonl`][f1], [`results/load7-kill-2.jsonl`][f2] | `late`, 13 | `restart-queue` |
| 15.2 s | Longest wait, then answered: whole server frozen for 15 s, light load (other run: 15.1 s) | [`results/hang-1.jsonl`][f3], [`results/hang-2.jsonl`][f4] | `late`, 15.2 | `freeze-15` |
| 19.7 s | The same near full load, frozen for 20 s (other run: 19.6 s) | [`results/load7-hang-2.jsonl`][f5], [`results/load7-hang-1.jsonl`][f6] | `late`, 19.7 | `freeze-load` |
| 29.8 s | Longest answered wait in one longer freeze of 36 s; the client gave up at 30 s | [`results/hang-long-1.jsonl`][f7] | `late`, 29.8 | `freeze-long` |
| 59.3 s | One first token on an RTX 5080 in a slow period that the lab could not explain | [`results/gpu-5080-fix/load/long-2-clients.jsonl`][f8] | `late`, 59.3 | `gpu-slow` |
| 58.8 to 70.2 s | New CPU server: `/health` said 200, first token this much later (one kind of CI machine; others 7 to 10 s; RTX 5080: 18 to 20 ms) | [`gateways/README.md`][f9] | `late`, 70 | `cpu-first-token` |
| never, in 60 to 130 s | Stuck engine with `/health` as the probe: never taken out of the Service before the run ended | [`README.md`][f10] "Does Kubernetes notice?", [`results/k8s-docs-engine-r2-1.jsonl`][f11], [`results/k8s-docs-engine-r2-2.jsonl`][f12] | `hang`, no seconds; agent runs 130 s | `no-probe` |

The first five numbers are the largest `ttft` in the file (`cpu-first-token` is read from the README table).

A preset sets the fault and how long a reference agent runs. It uses `--layout list` unless you give `--layout`,
because these lengths are not odd numbers of 15 s periods. In `swap`, a late answer can then find Save back in place. In
`list` one message arrives at 15 s, and an answer is stale if its wait spans that moment. So a preset starts the agent
5 s into the period (`--start`), and its first late answer is stale at every length here; later ones are not. A real agent
runs for its own time and may end the task before a long delay is over.

## Measured, with no preset

These are times until something noticed or recovered. They are not the delay of one answer.

| Measured | What it was | File |
| --- | --- | --- |
| 7 s | Stuck engine out of the Service, `/health_generate` readiness with short limits | [`README.md`][f10], [`results/k8s-fast-engine-r2-1.jsonl`][f13], [`results/k8s-fast-engine-r2-2.jsonl`][f14] |
| 64 s | The same with the 20 s limit of the vLLM guide | [`README.md`][f10], [`results/k8s-docs-generate-engine-r2-1.jsonl`][f15], [`results/k8s-docs-generate-engine-r2-2.jsonl`][f16] |
| 37 s, then 52 and 56 s | Stuck engine restarted by liveness probe, then back in the Service | [`README.md`][f10], [`results/k8s-fast-restart-engine-r2-1.jsonl`][f17], [`results/k8s-fast-restart-engine-r2-2.jsonl`][f18] |
| 45 s, 90 s | Alert fired on recordings: `VllmCannotGenerate`, `VllmRequestsWithoutTokens` | [`slo/DESIGN.md`][f19], [`slo/recorded/`][f20] |
| 61 s, 91 s | The same alerts, one live run (the lab says this data was not saved) | [`slo/DESIGN.md`][f19] |
| about 20.0 s | Gap inside an answer that was running when the server froze for 20 s; it then went on | [`results/load7-hang-1.jsonl`][f6] (`max_gap`) |
| 4.0 s, 7.6 s | Median wait for requests sent 2 to 17 s after a killed replica was healthy again | [`README.md`][f10], [`results/load7-kill-1.jsonl`][f1], [`results/load7-kill-2.jsonl`][f2] |
| about 13 s | Startup after a kill (the lab says this was not saved) | [`README.md`][f10] |
| 20.1 to 22.4 s | Process start to `/health` 200, RTX 5080, model already in the page cache | [`results/gpu-5080/README.md`][f21] |
| 6.5 s median, 9.8 s most | First token with 400 clients in the queue, RTX 5080 | [`results/gpu-5080/sre/load-e-queue.jsonl`][f22] |

## Not measured

- How long a stuck engine stays stuck with nobody acting. A real GPU hang was not tried at all; the freeze is `SIGSTOP`.
- A slow token stream (`slow`): no run has slow tokens, so there is no preset for it.
- An answer that stops half way and never goes on (`stall`): the gap above ended with the freeze. A killed server
  closes the connection, which is another fault.
- How long a restart takes with a large model.

[f1]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/load7-kill-1.jsonl
[f2]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/load7-kill-2.jsonl
[f3]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/hang-1.jsonl
[f4]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/hang-2.jsonl
[f5]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/load7-hang-2.jsonl
[f6]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/load7-hang-1.jsonl
[f7]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/hang-long-1.jsonl
[f8]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/gpu-5080-fix/load/long-2-clients.jsonl
[f9]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/gateways/README.md
[f10]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/README.md
[f11]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-docs-engine-r2-1.jsonl
[f12]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-docs-engine-r2-2.jsonl
[f13]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-fast-engine-r2-1.jsonl
[f14]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-fast-engine-r2-2.jsonl
[f15]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-docs-generate-engine-r2-1.jsonl
[f16]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-docs-generate-engine-r2-2.jsonl
[f17]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-fast-restart-engine-r2-1.jsonl
[f18]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/k8s-fast-restart-engine-r2-2.jsonl
[f19]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/slo/DESIGN.md
[f20]: https://github.com/YanpengQi7/inference-outage-lab/tree/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/slo/recorded
[f21]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/gpu-5080/README.md
[f22]: https://github.com/YanpengQi7/inference-outage-lab/blob/de9dbdb1640143ab4860f0c1b296840ea19fbdb2/results/gpu-5080/sre/load-e-queue.jsonl

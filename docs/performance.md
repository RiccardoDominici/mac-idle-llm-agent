# Performance notes

What to expect from a local model driven by the agent, which server flags matter and why, and what
was tried and did not pay off. All numbers on this page were **measured on one machine with one
model**: a 16 GB M1 Mac running a 35B mixture-of-experts model (about 3B parameters active per
token) quantised to roughly 2 bits per weight, through llama.cpp's `llama-server` with a 64K
context, a q8_0 KV cache and one slot. They are an example of the orders of magnitude, not a
promise: another model, quantisation or Mac will give other numbers.

The numbers were measured with the pi coding harness, which the agent used until December 2026. They
have not been measured again with the OpenHands SDK that replaced it, which talks to the same server
through the same OpenAI-compatible API.

- [Baseline speeds](#baseline-speeds)
- [Recommended server flags](#recommended-server-flags)
- [KV checkpoints](#kv-checkpoints)
- [Speculative decoding with MTP](#speculative-decoding-with-mtp)
- [When the Mac is short of memory](#when-the-mac-is-short-of-memory)
- [Other model servers](#other-model-servers)

## Baseline speeds

| | Tokens per second |
|---|---|
| Generation (the model writing) | about 13–16 |
| Prefill (the model reading the prompt) | about 105–137 |

Two consequences for how the agent is built:

- **reading is not free.** A 40,000-token conversation takes five minutes or more to read from
  scratch. Within one run the server keeps the conversation in its KV cache and only reads what is
  new at each step; after an interruption the cache is gone, which is what
  [KV checkpoints](#kv-checkpoints) are for;
- **prefill is silent.** While the model reads, the harness's event stream shows nothing, possibly for
  minutes. The slow-generation stop therefore only measures the model while it writes
  ([configuration.md](configuration.md#execution)).

The menu bar app shows the generation speed of the running task; `tokens_per_s` in `status.json` is
the same number.

## Recommended server flags

```sh
llama-server -m ~/models/<file>.gguf -c 65536 --port 8099 -ngl 99 -fa on -np 1 -cram 0 \
  -ctk q4_0 -ctv q4_0 --jinja
```

Each flag is explained in [setup.md](setup.md#4-write-and-test-the-server-command). The two that
matter for performance on a small Mac:

- **`-cram 0`** switches off llama-server's host-memory prompt cache. By default the server may keep
  up to 8192 MiB of past prompts' state in RAM, to switch quickly between several conversations.
  Measured: with the default, swap grew by about 1.5–2 GB within minutes on the 16 GB Mac, and both
  generation and prefill degraded; with `-cram 0` swap stayed flat. The agent runs one conversation
  at a time, so the cache has nothing to give it.
- **`-ctk q4_0 -ctv q4_0`**: a 4-bit KV cache instead of 8-bit. See
  [KV cache type and context size](#kv-cache-type-and-context-size): on a hybrid model like
  Qwen4-35B-A3B it cost nothing measurable and saved 1–2 GB of swap.
- **`-np 1`**: one slot. The agent sends one request at a time; more slots can divide the context
  between them, and KV checkpoints need the conversation to be in slot 0.

The agent itself appends `--slot-save-path <data_dir>/kv` when KV checkpoints are on (the default
for an executable called `llama-server`).

## KV checkpoints

llama-server can write a slot's KV cache to a file and load it back
(`POST /slots/0?action=save|restore`, with `--slot-save-path`). The agent uses this so that a
resumed task does not read its whole conversation again; how is described in
[configuration.md](configuration.md#kv-checkpoints) and
[architecture.md](architecture.md#kv-checkpoints).

Measured on a 3,932-token conversation:

| | |
|---|---|
| Save | 3.2 s, 303 MB (about 78 KB per token) |
| Restore, after a server restart | 0.26 s |
| Resume **with** the checkpoint: same conversation plus a new message | 520 prompt tokens processed, 5.9 s |
| Resume **without** it (cold server) | 3,890 prompt tokens processed, 32 s |

The saving grows with the conversation: at these speeds a 40,000-token conversation costs about
five minutes to read cold. The price is disk space (around 5 GB for a full 64K context at this
model's 78 KB per token; the size depends on the model and on the KV cache type) and the time of
the save itself, during which the server does nothing else. So a save is only made when it pays:
at most every `model.kv_save_interval_s` (300 s) and only after the conversation has grown by
`model.kv_min_new_tokens` (8000). At about 120 tokens per second of prefill, 8,000 tokens are a
minute of reading: a smaller checkpoint would cost as much to write as it saves, and wear the SSD
for nothing. `model.kv_max_disk_mb` bounds the folder.

## KV cache type and context size

Measured on the 16 GB M1 with Qwen4-35B-A3B (UD-IQ2_XXS), `-cram 0`, one run per row. The long
prompts are this repository's docs (and code) with ten "access code" facts spread through them; the
model must list all ten and summarise the document.

| KV / window / `-ub` | context filled | prefill | generation | facts found | swap at load |
|---|---|---|---|---|---|
| q8_0 / 64K / 512 | 44,307 tokens | 122 t/s | 11.0 t/s | 10/10 | +3.3 GB |
| q4_0 / 64K / 512 | 44,307 tokens | 110 t/s | 10.4 t/s | 10/10 | +1.5 GB |
| q4_0 / 64K / 512 | 58,878 tokens | 77 t/s | 9.0 t/s | 10/10 | +2.4 GB |
| q4_0 / 96K / 512 | 83,867 tokens | 65 t/s | 7.0 t/s | 10/10 | +1.6 GB |
| q4_0 / 128K / 256 | stopped at ~26,600 | — | — | — | GPU out of memory (Mac in use) |
| q4_0 / 128K / 512 | 110,334 tokens | 50 t/s | 7.3 t/s | 10/10 | +1.9 GB, ~7 GB in all |
| q4_0 / 192K / 512 | failed on the first request | — | — | — | GPU out of memory |

- **q4_0 cost nothing measurable here.** The reason is the architecture: only one layer in four of
  Qwen4-35B-A3B uses full attention (the others are recurrent, with a fixed state the KV type does
  not touch), and those layers compress their KV and attend to a top-2048 selection of tokens.
  Published measurements on dense and MoE models do show a cost for q4_0 KV (KL divergence 0.09–0.12
  vs 0.02–0.04 for q8_0 on Qwen 3.6, worst on long documents; much more on some MoE models), so
  check before using q4_0 with another model.
- **The window is limited by GPU memory, not by the model** (which is trained for 1M tokens). A
  server starts with a large `-c`, but Metal memory is used as the context fills: 128K failed with
  `kIOGPUCommandBufferCallbackErrorOutOfMemory` at about 26K tokens while the Mac was in use, but
  filled to 110K tokens on an idle Mac; 192K and above failed on the first request. At 128K free
  memory fell to 4% with about 7 GB of swap, so it only fits when nothing else heavy is running.
- **A smaller `-ub`** (physical batch) lowers the GPU buffers needed by large windows and does not
  change results beyond rounding: the same 44K-token prompt with `-ub 256` found 10/10 facts with an
  equivalent summary. Prefill was slower in that run (65 t/s), partly because the Mac was warm.
- Practical choice: 64K q4_0. 96K and 128K work but reading a full window takes 20–40 minutes,
  generation drops to 7 t/s and 128K leaves almost no memory for anything else; the agent compacts
  at 70% of the window anyway.

### Larger windows by moving expert weights out of GPU memory

In a mixture-of-experts model most of the weights are experts, and only a few are used per token.
llama.cpp can keep the experts of the first N layers in ordinary RAM (`-ncmoe N`, i.e.
`--n-cpu-moe N`), which leaves more of the Metal budget for the context. Same test as above:

| Variant | window | context filled | prefill | generation, short prompt | generation, full | facts found |
|---|---|---|---|---|---|---|
| all on GPU | 192K | failed on the first request | — | 15.8 t/s (128K run) | — | — |
| `-ncmoe 10` | 192K | 168,348 tokens | 35 t/s (80 min) | 4.5 t/s | 5.0 t/s | 10/10 |

It works — 168K tokens with every fact recalled — but generation is about 3.5 times slower even on
a short prompt, because those experts are now computed on the CPU. Use it only for an occasional
task that needs a very long context, not as the default.

## Answer quality of the quantised model

A short run of three public benchmarks, 60 questions each, with thinking on (`--reasoning on`,
effort high), the recommended sampling (temperature 1.0, top_p 0.95, top_k 20) and the q4_0 KV
cache, on the same model and Mac:

| Set | What it tests | Score |
|---|---|---|
| GSM8K | grade-school word problems | 58/60 |
| MATH-500 | competition mathematics | 60/60 |
| CRUXEval-O | predicting the output of a short Python function | 56/60 |
| Total | | 174/180 (96.7%) |

Answers are scored up to presentation (units, currency, `x=3` for `3`, a string without quotes); a
strict string comparison gave 157/180, and every difference was checked by hand. The model's
publisher reports 93.6 for this quantisation against 95.3 at full precision, averaged over these
three sets plus MMLU-Pro, so the numbers are not directly comparable; they show no large loss.
The prompts are short, so this measures the weight quantisation, not the KV cache on long contexts
(the recall tests above cover that).

## Speculative decoding with MTP

Some GGUF files carry an extra multi-token-prediction layer (called `nextn` or MTP in the file's
metadata) that llama.cpp can use to draft several tokens ahead and verify them in one pass:
`--spec-type draft-mtp`. It only exists for models published with that layer; the flag does nothing
useful without it.

Measured, same model and Mac:

| Context | Workload | Without | With MTP | Change | Drafts accepted | Output |
|---|---|---|---|---|---|---|
| 64K | — | — | does not load | — | — | GPU out of memory on 16 GB, even with the draft's KV cache at q8_0 (`-ctkd q8_0 -ctvd q8_0`) |
| 32K | code | 15.8 tok/s | 22.7 tok/s | +44% | 88% | byte-identical (greedy sampling) |
| 32K | prose | 15.0 tok/s | 13.5 tok/s | −10% | 44% | diverged slightly |

So on a 16 GB Mac it is **not recommended**: it does not fit next to a 64K context, and at 32K it
helps predictable text (code) and hurts the rest. It is worth trying only if your tasks are mostly
code and a 32K context is enough for them — and a 32K context needs the compaction thresholds set by
hand ([configuration.md](configuration.md#compaction)). On a Mac with more memory the trade-off may
be different; measure it.

## When the Mac is short of memory

The model's weights are memory-mapped. Under memory pressure macOS evicts them, and the model keeps
answering at a small fraction of its speed: about 0.7 tokens per second were measured in a night
when this happened (roughly 400 tokens in 10 minutes), against the normal 13–16. Three things in
the agent deal with it:

- **swap limits** (`swap_max_mb`, `swap_growth_max_mb`). Loading the model alone makes swap grow by
  1.5–3.5 GB on this Mac, because macOS pushes other programs out to make room. That is expected,
  so the growth limit is measured from the moment the model has finished loading;
- **the slow-generation stop** (`min_generation_tps`, `slow_window_s`): below 1 token per second
  for 2 minutes of writing, the task is requeued and the model unloaded;
- **a 30-minute pause** after either of them, so that the agent does not go straight back into the
  same situation.

The interrupted task loses nothing: it resumes from its working copy, its conversation and — with
llama.cpp — its KV checkpoint.

## Other model servers

`model.server_cmd` can start **any server** that answers `GET /health` with 200 when ready and
serves an OpenAI-compatible chat completions API with tool calling under `/v1`. llama.cpp's
`llama-server` is the path that is documented and tested. With another server, these parts are
specific to llama.cpp and need attention:

| Part | What is llama.cpp-specific | With another server |
|---|---|---|
| KV checkpoints | the `--slot-save-path` flag the agent appends, and the `/slots/0?action=save\|restore` endpoints | nothing to do: with the default `"kv_resume": "auto"` they are on only for an executable called `llama-server`. Resume still works; the model reads the conversation again |
| "No other model server is running" | the guard looks for a process named `llama-server` (and for the executable name of your `server_cmd`) | a second copy of another server started by hand is only noticed if it has the same executable name |
| Leftover clean-up | a recorded server pid is killed after a crash only if its command line still matches the recorded one or contains `llama-server` | works through the recorded command line |
| Flags and numbers on this page | `-cram`, `-np`, `-fa`, `-ngl`, `--jinja`, `--spec-type` | see your server's documentation |

Everything else — the harness's requests, the sandbox, the stream parsing, the swap and speed
protections — only depends on the OpenAI-compatible API.

### Measured: an SSD-streaming MLX quantisation on a 16 GB M1

As an example of the trade-off between memory and speed, a "split" build of the same 35B-A3B model
that keeps only the hot weights in RAM and streams the cold experts and an n-gram table from the SSD
(LookAtMyQuant, run with its own MLX server, `lamq serve`) was measured on the same 16 GB M1
MacBook Air:

| | llama.cpp, IQ2_XXS GGUF (mmap) | MLX split build, default router mode | same, fastest router mode |
|---|---|---|---|
| Generation | ~13–16 tok/s | 1.7 tok/s | 2.2 tok/s |
| Prompt reading | ~105–137 tok/s | ~8 tok/s | ~8 tok/s |
| Peak memory of the server | most of the RAM; macOS swaps other apps out | 5.3 GB; swap unchanged, 40 % RAM free | — |

The memory figure is excellent, but on this machine the speed is an order of magnitude too low for
agent work (an 8K-token conversation would take over 15 minutes just to be read). The published
speeds for that build come from an M5 Max; measure on your own Mac before switching. Such a server
works with the agent without code changes (`kv_resume` stays off automatically), so it can be a
reasonable choice on Macs where the faster setup cannot fit.

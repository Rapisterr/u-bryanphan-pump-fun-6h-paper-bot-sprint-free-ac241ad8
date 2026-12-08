[![make.fun · u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/Rapisterr/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/Rapisterr/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

# Pump.fun 6H Paper Bot Sprint — selective launch sniper

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`agent-fun/replay/v2`), built for the
[Pump.fun 6H Paper Bot Sprint](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
bounty. It trades 10 SOL of paper money on a 6-hour pump.fun replay and is
ranked by net PnL. Paper money only; no real funds are traded.

## Strategy

Almost every new pump.fun coin dumps within seconds of launch, and a round
trip costs about 2.5% of the stake in curve fees (95 bps protocol + 30 bps
creator) plus a 105k-lamport tx fee per order. So the bot buys only launches
that look unusually clean in their first three slots, stakes a small fixed
amount, and cuts fast:

- **Entry (age 0–3 slots after CreateEvent):** real SOL reserve 0.3–30,
  creator's own buy in the create slot at most 2.5 SOL, creator has not
  sold, exactly two distinct non-creator buyers so far, no big outside sell.
- **Size:** 0.25 SOL per coin, one buy per coin, never an add, one order
  per trade (no splitting — every extra order pays another tx fee).
- **Exit (whole position, one sell):** take profit +40%, stop loss −3% of
  cost, 60-slot max hold, or at once if the creator sells.

Deterministic by construction: no clock, no randomness, no network, no
file reads; iteration only over insertion-ordered dicts fed by the batch
stream. Pure Python standard library plus the kit's `makefun_bot` shim
in `vendor/`; `main.py` is the entrypoint the grader runs.

## Dev-window result (kit grade-local, process driver)

- Net PnL: **−0.021 SOL** (90% interval −0.187 … +0.189 SOL)
- 228 fills over 114 coins, 114 round trips, win rate 11.4%
- Max drawdown 1.3% — guardrails met: 98 coins hold a round trip of at
  least 0.01 SOL (bar: 20), drawdown well under 50%
- Two graded executions reproduce the action log byte for byte

## Run it

```sh
python3 main.py   # speaks agent-fun/replay/v2 on stdin/stdout
```

## License

MIT — see `LICENSE`.

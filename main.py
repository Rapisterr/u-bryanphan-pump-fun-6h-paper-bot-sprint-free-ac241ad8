"""Selective launch sniper for the pump.fun 6H paper bot sprint.

Idea: almost every new pump.fun coin dumps within seconds of launch, and the
curve fee (95 bps protocol + 30 bps creator) plus the per-order tx fee make
a round trip cost about 2.5% of the stake. So the bot only ever buys a
launch that looks unusually clean in its first three slots, stakes a small
fixed amount, and cuts it fast: take profit at +40%, stop loss at -3% of
cost, or a 60-slot time exit, whichever comes first. Winners are rare, so
the stop has to be tight and the size has to stay small; the edge is in
which launches are skipped, not in holding on.

Entry filter (all read off the launch tape, slots since CreateEvent <= 3):
  * real SOL reserve between 0.3 and 30 SOL at decision time;
  * the creator's own buy in the create slot is at most 2.5 SOL;
  * the creator has not sold yet;
  * exactly two distinct non-creator wallets have bought so far -- one
    buyer looks like a lone shill, three or more look like a bundled
    cluster waiting to dump;
  * no single outside sell larger than the whole real reserve, and total
    outside sells never exceed total buys.

One buy per coin, never an add. One sell per exit, whole position, no
order splitting: every extra order pays another 105k-lamport tx fee for
nothing. Deterministic: no clock, no randomness, no environment reads,
no file reads, iteration only over insertion-ordered dicts fed by the
batch stream. Diagnostics go to stderr only; stdout is the protocol.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line)

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
BPS = 10_000
CURVE_FEE_BPS = 125  # protocol 95 + creator 30

STAKE_LAMPORTS = 250_000_000      # 0.25 SOL target per coin
MIN_BUY_LAMPORTS = 5_000_000      # 0.005 SOL smallest buy worth the tx fee
MIN_REAL_LAMPORTS = 300_000_000   # 0.3 SOL
MAX_REAL_LAMPORTS = 30_000_000_000  # 30 SOL
MAX_DEV_BUY_LAMPORTS = 2_500_000_000  # 2.5 SOL creator buy in create slot
MIN_BUYERS = 2
MAX_BUYERS = 2
MAX_AGE_SLOTS = 3
TAKE_PROFIT_BPS = 4_000   # +40% over cost
STOP_LOSS_BPS = 300       # -3% under cost
MAX_HOLD_SLOTS = 60
BUY_SLIPPAGE_BPS = 10_000
SELL_SLIPPAGE_BPS = 10_000


class Coin:
    """Everything watched about one launch, from its CreateEvent on."""

    __slots__ = (
        "create_slot", "creator", "dev_buy", "trades", "buyers",
        "bought", "sold_by_others", "big_sell_bps", "dev_sold",
        "buys_sent", "spent", "done", "complete",
    )

    def __init__(self, slot, creator):
        self.create_slot = slot
        self.creator = creator
        self.dev_buy = 0
        self.trades = 0
        self.buyers = set()
        self.bought = 0
        self.sold_by_others = 0
        self.big_sell_bps = 0
        self.dev_sold = False
        self.buys_sent = 0
        self.spent = 0
        self.done = False
        self.complete = False


class Held:
    """A live position: when it opened, fees paid, best value seen."""

    __slots__ = ("opened_slot", "tx_paid", "best", "dev_sold_at_open")

    def __init__(self, opened_slot, tx_paid, dev_sold_at_open):
        self.opened_slot = opened_slot
        self.tx_paid = tx_paid
        self.best = 0
        self.dev_sold_at_open = dev_sold_at_open


def sell_value(tokens, vq, vt):
    """Lamports a sell of `tokens` pays after the 1.25% curve fee."""
    if tokens <= 0 or vt <= 0:
        return 0
    quote = (tokens * vq) // (vt + tokens)
    fee = (quote * CURVE_FEE_BPS + BPS - 1) // BPS
    return quote - fee


class Sniper:
    def __init__(self):
        self.coins = {}
        self.held = {}
        self.selling = set()
        self.batches = 0
        self.buys = 0
        self.sells = 0

    def on_batch(self, state, batch):
        self.batches += 1
        slot = batch["slot"]
        tx = state.tx_fee_lamports()
        cap = state.hello["caps"]["max_orders_per_batch"]
        orders = []

        # --- events first: watch every launch from its CreateEvent ---
        # (events before fills, so a creator sell in the same batch as
        # a buy fill is already visible when the position is opened)
        for event in batch["events"]:
            kind = event["event"]
            mint = event["mint"]
            if kind == "CreateEvent":
                self.coins[mint] = Coin(int(event["slot"]), event["creator"])
            elif kind == "TradeEvent":
                coin = self.coins.get(mint)
                if coin is None:
                    continue
                amount = int(event["sol_amount"])
                coin.trades += 1
                is_dev = event["user"] == coin.creator
                if event["is_buy"]:
                    coin.bought += amount
                    if is_dev and int(event["slot"]) == coin.create_slot:
                        coin.dev_buy += amount
                    elif not is_dev:
                        coin.buyers.add(event["user"])
                elif is_dev:
                    coin.dev_sold = True
                else:
                    coin.sold_by_others += amount
                    reserve_before = int(event["real_quote_reserves"]) + amount
                    if reserve_before > 0:
                        bps = (amount * BPS) // reserve_before
                        if bps > coin.big_sell_bps:
                            coin.big_sell_bps = bps
            else:  # CompleteEvent
                coin = self.coins.get(mint)
                if coin is not None:
                    coin.complete = True
                    coin.done = True

        # --- fills: track positions opened, fees paid, harness closes ---
        for fill in batch["fills"]:
            cid = fill["client_id"]
            if cid.startswith("_"):
                self.held.pop(fill["mint"], None)
                self.selling.discard(fill["mint"])
                continue
            mint = fill["mint"]
            held = self.held.get(mint)
            if held is not None and fill["status"] != "rejected":
                held.tx_paid += int(fill["tx_fee_lamports"])
            if (fill["side"] == "buy" and fill["status"] == "filled"
                    and mint not in self.held):
                coin = self.coins.get(mint)
                self.held[mint] = Held(
                    int(fill["slot"]), 0,
                    coin.dev_sold if coin is not None else False,
                )
        for mint in list(self.selling):
            still = any(
                p.order["mint"] == mint and p.order["side"] == "sell"
                for p in state.pending.values()
            )
            if not still:
                self.selling.discard(mint)
        for mint in list(self.held):
            if state.positions.get(mint) is not None or mint in self.selling:
                continue
            pending_buy = any(
                p.order["mint"] == mint and p.order["side"] == "buy"
                for p in state.pending.values()
            )
            if not pending_buy:
                del self.held[mint]

        marks = {}
        for mark in batch["marks"]:
            marks[mark["mint"]] = (
                int(mark["virtual_quote_reserves"]),
                int(mark["virtual_token_reserves"]),
            )

        # --- exits first: take profit, stop loss, time, creator sells ---
        for mint, pos in list(state.positions.items()):
            if len(orders) >= cap or mint in self.selling:
                continue
            curve = state.curves.get(mint)
            if curve is None:
                continue
            # Do not skip a completed curve here: the harness closes it,
            # but a sell decided on its final reserves can still fill in
            # this batch, and skipping forfeits that exit.
            held = self.held.get(mint)
            if held is None:
                coin = self.coins.get(mint)
                held = Held(slot, tx, coin.dev_sold if coin is not None else False)
                self.held[mint] = held
            pair = marks.get(mint)
            if pair is None:
                pair = (
                    int(curve.virtual_quote_reserves),
                    int(curve.virtual_token_reserves),
                )
            value = sell_value(int(pos.token_amount), pair[0], pair[1]) - tx
            basis = int(pos.cost_lamports) + held.tx_paid
            if value > held.best:
                held.best = value
            coin = self.coins.get(mint)
            exit_now = False
            if basis > 0:
                if value * BPS >= basis * (BPS + TAKE_PROFIT_BPS):
                    exit_now = True
                if value * BPS <= basis * (BPS - STOP_LOSS_BPS):
                    exit_now = True
            if slot - held.opened_slot >= MAX_HOLD_SLOTS:
                exit_now = True
            if (coin is not None and coin.dev_sold
                    and not held.dev_sold_at_open):
                exit_now = True
            if not exit_now:
                continue
            orders.append({
                "side": "sell", "mint": mint,
                "token_amount": pos.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
            self.selling.add(mint)
            self.sells += 1
            if coin is not None:
                coin.done = True

        # --- entries: one small buy per clean launch, never an add ---
        free = state.free_cash_lamports()
        open_slots = state.committed_position_count()
        max_open = state.hello["caps"]["max_open_positions"]
        for mint, coin in self.coins.items():
            if len(orders) >= cap:
                break
            if coin.done or coin.complete or coin.buys_sent > 0:
                continue
            age = slot - coin.create_slot
            if age > MAX_AGE_SLOTS:
                coin.done = True
                continue
            if age < 0 or open_slots >= max_open:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if coin.dev_sold:
                coin.done = True
                continue
            real_sol = int(curve.real_quote_reserves)
            if real_sol < MIN_REAL_LAMPORTS or real_sol > MAX_REAL_LAMPORTS:
                continue
            if coin.dev_buy > MAX_DEV_BUY_LAMPORTS:
                continue
            n_buyers = len(coin.buyers)
            if n_buyers < MIN_BUYERS or n_buyers > MAX_BUYERS:
                continue
            if (coin.bought > 0
                    and coin.sold_by_others * BPS > coin.bought * BPS):
                continue
            if coin.big_sell_bps > BPS:
                continue
            amount = min(STAKE_LAMPORTS - coin.spent,
                         state.max_buy_lamports(mint))
            if amount < MIN_BUY_LAMPORTS:
                continue
            if free < amount + 6 * tx:
                continue
            orders.append({
                "side": "buy", "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            self.buys += 1
            coin.buys_sent += 1
            coin.spent += amount
            free -= amount + tx
            open_slots += 1
        return orders

    def on_done(self, state, done):
        import sys as _sys
        _sys.stderr.write(
            "sniper done: batches=%d buys=%d sells=%d cash=%d\n"
            % (self.batches, self.buys, self.sells, state.cash)
        )


if __name__ == "__main__":
    _bot = Sniper()
    makefun_bot.run(_bot.on_batch, on_done=_bot.on_done)

"""Exercise the tracer with language features that are easy to get wrong.

    pyvistrace run --serve examples/edge_cases/main.py
"""

import asyncio
import functools
import threading
from dataclasses import dataclass, field


def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)


def safe_div(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        return float("inf")
    finally:
        a = None  # noqa: F841 - a change inside finally


def fails(depth):
    if depth == 0:
        raise ValueError("bottom reached")
    return fails(depth - 1)


def countdown(n):
    while n > 0:
        received = yield n
        n -= 1 if received is None else received
    return "liftoff"


def timed(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        return result
    return wrapper


@timed
def decorated(x, *rest, scale=1, **options):
    total = x + sum(rest)
    return total * scale


class Account:
    __slots__ = ("owner", "_balance")

    def __init__(self, owner, balance=0):
        self.owner = owner
        self._balance = balance

    @property
    def balance(self):
        return self._balance

    def deposit(self, amount):
        if amount <= 0:
            raise ValueError("amount must be positive")
        self._balance += amount
        return self._balance


@dataclass
class Inventory:
    items: dict = field(default_factory=dict)

    def add(self, name, qty=1):
        self.items[name] = self.items.get(name, 0) + qty
        return self.items[name]


def mutate_in_place(values):
    values.append(len(values))
    values[0] = -1
    del values[1]
    return values


def closures():
    counter = 0

    def bump():
        nonlocal counter
        counter += 1
        return counter

    squares = [x * x for x in range(5)]
    by_parity = {x % 2: x for x in squares}
    pick = sorted(squares, key=lambda v: -v)
    bump()
    bump()
    return counter, by_parity, pick


def long_loop(n):
    acc = 0
    for i in range(n):
        acc += i % 7
    return acc


def classify(items, path):
    counts = {"small": 0, "big": 0, "other": 0}
    with open(path, "w", encoding="utf-8") as log:
        for item in items:
            match item:
                case int(n) if n < 10:
                    counts["small"] += 1
                case int():
                    counts["big"] += 1
                case _:
                    counts["other"] += 1
            log.write(f"{item}\n")
    tries = 0
    while tries < 3:
        tries += 1
        if counts["other"] > 5:
            break
    else:
        counts["retries"] = tries
    try:
        ratio = counts["small"] / counts["big"]
    except ZeroDivisionError:
        ratio = None
    finally:
        counts["done"] = True
    return counts, ratio


def worker(name, results):
    results[name] = fib(10)


async def fetch(delay, value):
    await asyncio.sleep(delay)
    return value * 2


async def gather_all():
    a, b = await asyncio.gather(fetch(0.01, 1), fetch(0.0, 2))
    return a + b


def main():
    results = {"fib": fib(8), "div": safe_div(1, 0)}
    try:
        fails(3)
    except ValueError as exc:
        results["error"] = str(exc)

    gen = countdown(5)
    results["countdown"] = [next(gen), gen.send(2), next(gen)]

    results["decorated"] = decorated(1, 2, 3, scale=2, mode="x")

    acct = Account("ada", 10)
    acct.deposit(5)
    try:
        acct.deposit(-1)
    except ValueError:
        pass
    results["balance"] = acct.balance

    inv = Inventory()
    inv.add("apple")
    inv.add("apple", 2)
    results["inventory"] = inv

    results["mutated"] = mutate_in_place([1, 2, 3])
    results["closures"] = closures()
    results["loop"] = long_loop(5000)
    import os
    import tempfile
    log_path = os.path.join(tempfile.gettempdir(), "pyvistrace_edge_cases.log")
    results["classify"] = classify([1, 50, "x", 3, 2.5], log_path)

    shared = {}
    threads = [threading.Thread(target=worker, args=(f"t{i}", shared)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    results["threads"] = shared

    results["async"] = asyncio.run(gather_all())
    return results


if __name__ == "__main__":
    print(main())

#!/usr/bin/env python3
"""Public integer inference specification for the 330-coefficient neural test."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

ALPHABET = 'abcdefghijklmnopqrstuvwxyz '
SEP, EOS, BOS, VOCAB = 27, 28, 29, 30
LEGAL = tuple(range(27)) + (EOS,)
NAMES = ('wx', 'wh', 'bh', 'wo', 'bo', 'wp', 'wc')
DECODER = 'conditional_previous_character_and_reply_position'


def validate(weights):
    h = weights['hidden']
    if type(h) is not int or h not in (4, 8):
        raise ValueError('only the declared H4/H8 profiles are supported')
    for field, expected in (('weight_bits', 3), ('weight_fraction_bits', 2),
                            ('weight_scale', 4), ('hidden_scale', 64),
                            ('position_bits', 6), ('decoder', DECODER),
                            ('independent_context_projection', True)):
        if weights.get(field) != expected:
            raise ValueError(f'invalid {field}: {weights.get(field)!r}')
    dimensions = {'wx': (30, h), 'wh': (h, h), 'wo': (h, 30),
                  'wp': (6, h), 'wc': (h, h)}
    values = []
    for name, (rows, columns) in dimensions.items():
        matrix = weights[name]
        if not isinstance(matrix, list) or len(matrix) != rows:
            raise ValueError(f'{name} rows')
        for row in matrix:
            if not isinstance(row, list) or len(row) != columns:
                raise ValueError(f'{name} columns')
            values.extend(row)
    for name, count in (('bh', h), ('bo', 30)):
        vector = weights[name]
        if not isinstance(vector, list) or len(vector) != count:
            raise ValueError(f'{name} size')
        values.extend(vector)
    if any(type(v) is not int or not -4 <= v <= 3 for v in values):
        raise ValueError('all effective coefficients must be signed int3')
    if weights.get('fixed_residual_diagonal', 0) != 0:
        raise ValueError('this profile has no fixed residual coefficient')
    return dict(hidden=h, coefficient_count=len(values), coefficient_min=min(values),
                coefficient_max=max(values), learned_weight_bits=3,
                effective_weight_bits=3, hidden_bits=7, hidden_fraction_bits=6)


def token_of_ascii(value):
    """Accept ASCII letters and space; uppercase maps to lowercase."""
    if 65 <= value <= 90:
        value += 32
    if 97 <= value <= 122:
        return value - 97
    return 26 if value == 32 else None


def tokenize(prompt):
    return [token for value in prompt.encode('ascii', errors='ignore')
            if (token := token_of_ascii(value)) is not None]


def round_clip(accumulator):
    # Arithmetic division floors negative values; half ties round toward +inf.
    return max(-64, min(63, (accumulator + 2) // 4))


class IntegerModel:
    def __init__(self, weights):
        self.contract = validate(weights)
        self.weights, self.hidden = weights, weights['hidden']

    def step(self, state, token):
        if not 0 <= token < VOCAB or len(state) != self.hidden:
            raise ValueError('invalid encoder state/token')
        w = self.weights
        return [round_clip(64 * (w['wx'][token][j] + w['bh'][j]) +
                           sum(state[i] * w['wh'][i][j] for i in range(self.hidden)))
                for j in range(self.hidden)]

    def encode_tokens(self, tokens):
        state = self.step([0] * self.hidden, BOS)
        for token in tokens:
            state = self.step(state, token)
        return self.step(state, SEP)

    def encode(self, prompt):
        return self.encode_tokens(tokenize(prompt))

    def decode(self, context, previous_token, position):
        if len(context) != self.hidden or not 0 <= previous_token < VOCAB or not 0 <= position < 64:
            raise ValueError('invalid decoder arguments')
        w = self.weights
        return [round_clip(sum(context[i] * w['wc'][i][j] for i in range(self.hidden)) +
                           64 * (w['wx'][previous_token][j] + w['bh'][j] +
                                 sum(w['wp'][bit][j] for bit in range(6) if (position >> bit) & 1)))
                for j in range(self.hidden)]

    def scores(self, state):
        w = self.weights
        return [64 * w['bo'][token] + sum(state[i] * w['wo'][i][token]
                                        for i in range(self.hidden)) for token in range(VOCAB)]

    def generate(self, prompt, limit=64):
        if not 1 <= limit <= 64:
            raise ValueError('output limit must be 1..64')
        context, previous, tokens = self.encode(prompt), SEP, []
        for position in range(limit):
            scores = self.scores(self.decode(context, previous, position))
            previous = max(LEGAL, key=lambda token: scores[token])
            tokens.append(previous)
            if previous == EOS:
                break
        ended = tokens[-1] == EOS
        visible = tokens[:-1] if ended else tokens
        # The hardware reserves position 63 for a forced EOS. Keep natural
        # generation separate so hitting that cap cannot improve quality scores.
        forced = not ended and len(tokens) == 64
        hardware_tokens = tokens[:-1] + [EOS] if forced else list(tokens)
        hardware_visible = hardware_tokens[:-1] if hardware_tokens[-1] == EOS else hardware_tokens
        return dict(text=''.join(ALPHABET[token] for token in visible), terminated=ended,
                    tokens=tokens, hardware_tokens=hardware_tokens,
                    hardware_text=''.join(ALPHABET[token] for token in hardware_visible),
                    forced_eos_at_cap=forced)


def main():
    # Functional execution is restricted to the SSH framework by the caller.
    import sys
    if sys.platform != 'linux':
        raise RuntimeError('run inference inside the SSH Linux 16 GiB framework')
    parser = argparse.ArgumentParser()
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--prompt', required=True)
    args = parser.parse_args()
    print(json.dumps(IntegerModel(json.loads(args.weights.read_text())).generate(args.prompt)))


if __name__ == '__main__':
    main()

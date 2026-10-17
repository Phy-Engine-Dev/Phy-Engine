"""Independent, strict H4 int3/Q2 mathematical oracle (no RTL exporter imports)."""
import json
from pathlib import Path

LETTERS = 'abcdefghijklmnopqrstuvwxyz '
SEP, EOS, BOS = 27, 28, 29
LEGAL = tuple(range(27)) + (EOS,)
NAMES = ('wx', 'wh', 'bh', 'wo', 'bo', 'wp', 'wc')


class Model:
    def __init__(self, value):
        self.w = json.loads(Path(value).read_text()) if isinstance(value, (str, Path)) else value
        w = self.w
        required = dict(hidden=4, weight_bits=3, weight_fraction_bits=2,
                        hidden_scale=64, weight_scale=4, position_bits=6,
                        decoder='conditional_previous_character_and_reply_position',
                        independent_context_projection=True)
        for key, expected in required.items():
            assert w.get(key) == expected, (key, w.get(key), expected)
        assert w.get('fixed_residual_diagonal', 0) == 0
        shape = {'wx': (30, 4), 'wh': (4, 4), 'bh': (4,), 'wo': (4, 30),
                 'bo': (30,), 'wp': (6, 4), 'wc': (4, 4)}
        def check(v, dims):
            if not dims:
                assert type(v) is int and -4 <= v <= 3
            else:
                assert type(v) is list and len(v) == dims[0]
                for child in v: check(child, dims[1:])
        for name, dims in shape.items(): check(w[name], dims)

    @staticmethod
    def clip(raw):
        return max(-64, min(63, (raw + 2) // 4))

    def encoder(self, state, token):
        w = self.w
        return [self.clip(64 * (w['wx'][token][d] + w['bh'][d]) +
                          sum(state[s] * w['wh'][s][d] for s in range(4))) for d in range(4)]

    def decoder(self, context, previous, position):
        w = self.w
        return [self.clip(64 * (w['wx'][previous][d] + w['bh'][d] +
                            sum(w['wp'][b][d] for b in range(6) if position & (1 << b))) +
                          sum(context[s] * w['wc'][s][d] for s in range(4))) for d in range(4)]

    def scores(self, hidden):
        return [64 * self.w['bo'][t] + sum(hidden[s] * self.w['wo'][s][t]
                for s in range(4)) for t in range(30)]

    def winner(self, hidden):
        scores = self.scores(hidden)
        return max(LEGAL, key=lambda t: scores[t])

    def context(self, prompt):
        state = self.encoder([0] * 4, BOS)
        for letter in prompt.lower():
            assert letter in LETTERS
            state = self.encoder(state, LETTERS.index(letter))
        return self.encoder(state, SEP)

    def reply(self, prompt):
        context, previous, tokens, natural = self.context(prompt), SEP, [], False
        for position in range(64):
            predicted = self.winner(self.decoder(context, previous, position))
            token = EOS if position == 63 else predicted
            tokens.append(token)
            if token == EOS:
                natural = predicted == EOS
                break
            previous = token
        return dict(tokens=tokens, text=''.join(LETTERS[t] for t in tokens[:-1]),
                    natural_eos=natural, forced_eos=not natural)

    def rom_words(self):
        w = self.w
        values = ([v for row in w['wx'] for v in row] +
                  [w['wh'][s][d] for d in range(4) for s in range(4)] + w['bh'] +
                  [w['wo'][s][t] if t in LEGAL else 0 for t in range(30) for s in range(4)] +
                  [w['bo'][t] if t in LEGAL else 0 for t in range(30)] +
                  [w['wp'][b][d] for d in range(4) for b in range(6)] +
                  [w['wc'][s][d] for d in range(4) for s in range(4)])
        assert len(values) == 330
        return values + [0] * (512 - len(values))

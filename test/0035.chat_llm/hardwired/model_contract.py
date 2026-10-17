"""Validate the integer model before compiling it into fixed neural wiring.

Learned coefficient precision and effective precision can differ when a fixed
identity diagonal is added. Every bound and Verilog literal must use the actual
effective integers, while reports retain the learned precision separately.
"""
from __future__ import annotations

VOCAB = 30
CONDITIONAL = 'conditional_previous_character_and_reply_position'


def validate_model(weights):
    def integer(value, label):
        if type(value) is not int:
            raise ValueError(f'{label} must be an integer, not {type(value).__name__}')
        return value

    h = integer(weights['hidden'], 'hidden')
    storage_bits = integer(weights['weight_bits'], 'weight_bits')
    learned_bits = integer(weights.get('learned_weight_bits', storage_bits),
                           'learned_weight_bits')
    effective_bits = integer(weights.get('effective_weight_bits', weights['weight_bits']),
                             'effective_weight_bits')
    fraction = integer(weights['weight_fraction_bits'], 'weight_fraction_bits')
    if h < 2 or min(learned_bits, effective_bits) < 2 or fraction < 1:
        raise ValueError('hidden, coefficient precision and fraction are out of range')
    if storage_bits != learned_bits:
        raise ValueError('weight_bits must describe learned_weight_bits consistently')
    if weights.get('hidden_scale') != 64:
        raise ValueError('the hardware hidden state requires exact signed Q6 values')
    if weights.get('weight_scale', 1 << fraction) != 1 << fraction:
        raise ValueError('weight_scale does not match weight_fraction_bits')

    decoder = weights.get('decoder')
    if decoder not in (None, CONDITIONAL, 'plain_recurrent_character_language_model'):
        raise ValueError('unknown decoder; refusing to change model semantics implicitly')
    conditional = decoder == CONDITIONAL
    dimensions = {'wx': (VOCAB, h), 'wh': (h, h), 'wo': (h, VOCAB)}
    if conditional:
        dimensions.update(wc=(h, h), wp=(6, h))
    values = []
    for name, (rows, columns) in dimensions.items():
        matrix = weights[name]
        if not isinstance(matrix, list) or len(matrix) != rows:
            raise ValueError(f'{name} must have {rows} rows')
        for row_index, row in enumerate(matrix):
            if not isinstance(row, list) or len(row) != columns:
                raise ValueError(f'{name}[{row_index}] must have {columns} columns')
            values.extend(integer(value, f'{name}[{row_index}][{column}]')
                          for column, value in enumerate(row))
    for name, length in (('bh', h), ('bo', VOCAB)):
        vector = weights[name]
        if not isinstance(vector, list) or len(vector) != length:
            raise ValueError(f'{name} must have {length} entries')
        values.extend(integer(value, f'{name}[{index}]')
                      for index, value in enumerate(vector))
    lower, upper = -(1 << (effective_bits - 1)), (1 << (effective_bits - 1)) - 1
    if min(values) < lower or max(values) > upper:
        raise ValueError('actual coefficients exceed effective_weight_bits; refusing a lossy export')
    fixed_diagonal = integer(weights.get('fixed_residual_diagonal', 0),
                             'fixed_residual_diagonal')
    if fixed_diagonal:
        if any(weights['wh'][index][index] != fixed_diagonal for index in range(h)):
            raise ValueError('the Wh diagonal differs from fixed_residual_diagonal')
    learned_lower = -(1 << (learned_bits - 1))
    learned_upper = (1 << (learned_bits - 1)) - 1
    learned_values = []
    for name, (rows, columns) in dimensions.items():
        learned_values.extend(weights[name][row][column]
                              for row in range(rows) for column in range(columns)
                              if not (fixed_diagonal and name == 'wh' and row == column))
    learned_values += weights['bh'] + weights['bo']
    if min(learned_values) < learned_lower or max(learned_values) > learned_upper:
        raise ValueError('learned coefficients exceed learned_weight_bits')
    return dict(hidden=h, learned_weight_bits=learned_bits,
                effective_weight_bits=effective_bits, weight_fraction_bits=fraction,
                coefficient_min=min(values), coefficient_max=max(values),
                fixed_residual_diagonal=fixed_diagonal,
                conditional_decoder=conditional)

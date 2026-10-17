#!/usr/bin/env python3
"""Derive a partial-cache clock observer without editing the sealed full observer."""
import hashlib
from pathlib import Path


REFERENCE_SHA = 'd2b224b4155208facf1ea61ab1f2dd190159f19fe73a4c7e8c25b29472e06ddb'


def once(source, before, after):
    assert source.count(before) == 1, before
    return source.replace(before, after)


def main():
    original = Path(__file__).with_name('observe_cached_core_clocks.py').resolve()
    raw = original.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == REFERENCE_SHA, 'Sealed full-cache observer changed'
    source = raw.decode()
    source = once(source, 'def extra_fixtures(weights, reference):',
                  'def extra_fixtures(weights, reference, cache_rows):')
    source = once(source, 'for(cache_row=0;cache_row<16;cache_row=cache_row+1)',
                  'for(cache_row=0;cache_row<dut.CACHE_ROWS;cache_row=cache_row+1)')
    source = once(source, 'for row,asynchronous in ((0,False),(4,False),(8,True)):',
                  'for row,asynchronous in ((0,False),(min(4,cache_rows-1),False),(min(8,cache_rows-1),True)):')
    marker = "    weights=json.loads((base/'model/weights.json').read_text())"
    source = once(source, marker, marker + '''
    cache_rows=int(re.search(r'parameter integer CACHE_ROWS = (\\d+)',(base/'chat_lm.v').read_text())[1])
    assert cache_rows in (4,8,16)
    projection_startup=9*cache_rows''')
    source = once(source, "reference_path]\n    before=", "reference_path,Path(ORIGINAL_REFERENCE_PATH)]\n    before=")
    source = once(source, 'extra_fixtures(weights,reference)',
                  'extra_fixtures(weights,reference,cache_rows)')
    assert source.count('144') == 3
    source = source.replace('144', 'projection_startup')
    source = once(source,
        "    assert cache_cases.keys()=={'warm_repeat','new_input','partial_rollback_0_0','partial_rollback_4_0','partial_rollback_8_1'}",
        "    assert cache_cases.keys()=={'warm_repeat','new_input','partial_rollback_0_0',f'partial_rollback_{min(4,cache_rows-1)}_0',f'partial_rollback_{min(8,cache_rows-1)}_1'}")
    source = once(source,
        "        'encoder_cycle_observations':encoder,",
        "        'cache_rows':cache_rows,\n"
        "        'unmodified_clock_observer_reference':{'path':ORIGINAL_REFERENCE_PATH,'sha256':ORIGINAL_REFERENCE_SHA,'executed_source_sha256':EXECUTED_REFERENCE_SHA},\n"
        "        'encoder_cycle_observations':encoder,")
    source = once(source,
        '    assert len(set(encoder))==len(set(following))==1',
        '    assert len(set(encoder))==len(set(following))==1\n'
        '    assert set(encoder)=={178} and set(following)=={498-projection_startup}')
    namespace = {'__name__': '__main__', '__file__': str(Path(__file__).resolve()),
                 'ORIGINAL_REFERENCE_PATH': str(original), 'ORIGINAL_REFERENCE_SHA': REFERENCE_SHA,
                 'EXECUTED_REFERENCE_SHA': hashlib.sha256(source.encode()).hexdigest()}
    exec(compile(source, str(original) + '[partial-cache-derivative]', 'exec'), namespace)
    assert hashlib.sha256(original.read_bytes()).hexdigest() == REFERENCE_SHA


if __name__ == '__main__':
    main()

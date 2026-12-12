import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('app_updates', Path(__file__).with_name('summarize_app_updates.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def table(rows):
    columns = ['start', 'duration', 'process', 'display', 'swap-id', 'surface-id', 'containment-level']
    schema = ''.join(f'<col><mnemonic>{c}</mnemonic></col>' for c in columns)
    return f'<trace-query-result><node><schema name="hitches-updates">{schema}</schema>{rows}</node></trace-query-result>'


def row(start, duration, swap=1, level=0, pid=12):
    return (f'<row><start-time>{start}</start-time><duration>{duration}</duration>'
            f'<process><pid>{pid}</pid></process><display-name>D</display-name>'
            f'<uint32>{swap}</uint32><uint32>2</uint32><uint32>{level}</uint32></row>')


def test_excludes_children_other_pids_and_outside_window():
    xml = table(row(10, 5) + row(10, 999, level=1) + row(10, 999, pid=99) + row(100, 999))
    result = module.summarize(xml, 12, 0, 100, 6)
    assert result['unique_frame_keys'] == 1
    assert result['within_budget_percent'] == 100
    assert not result['whole_frame_acceptance']


def test_duplicate_and_overlapping_update_intervals_are_not_double_counted():
    xml = table(row(0, 10) + row(0, 10) + row(5, 10) + row(20, 10, swap=2))
    result = module.summarize(xml, 12, 0, 100, 12)
    assert result['unique_frame_keys'] == 2
    assert result['within_budget_percent'] == 50
    assert result['max_update_ms'] == 15 / 1e6


def test_reference_rows_and_empty_target_do_not_fabricate_frames():
    first = row(0, 1).replace('<process>', '<process id="p">')
    second = row(2, 1, swap=2).replace('<process><pid>12</pid></process>', '<process ref="p"/>')
    assert module.summarize(table(first + second), 12, 0, 10)['unique_frame_keys'] == 2
    assert module.summarize(table(first), 99, 0, 10)['within_budget_percent'] is None


def test_invalid_export_fails_closed():
    with pytest.raises(ValueError):
        module.summarize('<root/>', 12, 0, 100)
    with pytest.raises(ValueError):
        module.summarize(table(row(0, -1)), 12, 0, 100)

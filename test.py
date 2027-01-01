import sys

from pretext_py import layout_test
from pretext_py.test_intl_segmenter import unicode
from pretext_py.test_intl_segmenter import grapheme
from pretext_py.test_intl_segmenter import word


def run_layout_tests():
    layout_test.test_prepare_invariants()
    layout_test.test_rich_inline_invariants()
    layout_test.test_layout_invariants()


layout_test.test_measurement_invariants()

if sys.version_info < (3, 12):
    print('Skipping unicode-segment tests; the optional test extra requires Python 3.12 or newer.')
    hasCustomSegmenter = False
else:
    try:
        layout_test.test_use_custom_word_segmenter()
    except ModuleNotFoundError as error:
        if error.name != 'unicode_segment':
            raise
        print('Skipping unicode-segment tests; install the optional test extra: pip install -e ".[test]"')
        hasCustomSegmenter = False
    else:
        hasCustomSegmenter = True

if hasCustomSegmenter:
    run_layout_tests()

layout_test.test_use_default_segmenter()
run_layout_tests()

layout_test.test_line_text_cache_lifecycle()
layout_test.test_custom_canvas_lifecycle()
layout_test.test_font_backend_caches()
layout_test.test_engine_profile_contracts()

import copy

import config


def section(name, **overrides):
    expected = copy.deepcopy(config.DEFAULT_CONFIG[name])
    expected.update(copy.deepcopy(overrides))
    return expected

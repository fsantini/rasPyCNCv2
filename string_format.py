import re

import pycnc_config

rePattern = re.compile("%([^%]+)%")

_config_namespace = {k: v for k, v in vars(pycnc_config).items() if not k.startswith('_')}


# Formats a string by replacing placeholder in the form %CONFIG_PARAM% with configuration parameters
# (simple expressions such as %BTN_OK+1% are allowed)
def config_string_format(s):
    def replace(match):
        try:
            return str(eval(match.group(1), {'__builtins__': {}}, _config_namespace))
        except Exception:
            return ""

    return rePattern.sub(replace, s)

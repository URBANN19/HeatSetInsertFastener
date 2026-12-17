import importlib
import os
import sys

ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
if ADDIN_DIR in sys.path:
    sys.path.remove(ADDIN_DIR)
sys.path.insert(0, ADDIN_DIR)

# Reload submodules so Stop -> Run in Fusion always picks up updated code immediately.
for _mod_name in (
    'config',
    'lib.fusionAddInUtils.general_utils',
    'lib.fusionAddInUtils.event_utils',
    'lib.fusionAddInUtils',
    'commands.insertFastener.entry',
    'commands',
):
    if _mod_name in sys.modules:
        try:
            importlib.reload(sys.modules[_mod_name])
        except Exception:
            pass

import commands
from lib import fusionAddInUtils as futil


def run(context):
    try:
        commands.start()
    except:
        futil.handle_error('HeatSetInsertFastener: run', show_message_box=True)


def stop(context):
    try:
        futil.clear_handlers()
        commands.stop()
    except:
        futil.handle_error('HeatSetInsertFastener: stop')

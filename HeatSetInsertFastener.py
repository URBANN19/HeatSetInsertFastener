import os
import sys

ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
if ADDIN_DIR in sys.path:
    sys.path.remove(ADDIN_DIR)
sys.path.insert(0, ADDIN_DIR)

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

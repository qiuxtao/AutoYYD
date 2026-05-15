import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(BASE_DIR, "logs")
SYSTEM_LOG_PATH = os.path.join(LOG_DIR, "system.log")

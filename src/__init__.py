"""The Morning Times: news aggregator with a daily AI-written morning brief."""

import os

# Set at image build time by CI from the git tag (vX.Y.Z -> X.Y.Z) or commit (sha-xxxxxxx).
# Not APP_VERSION: APP_* variables are config overrides (see settings.py).
__version__ = os.environ.get("MORNING_TIMES_VERSION") or "0.0.0-dev"

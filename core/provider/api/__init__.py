# --------------------------------------------------------------------------
# Info      :   Identify stored API model references without loading any network client or credentials.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Adapters consume prepared input and emit neutral inference events; they never run tools.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------


def is_api_model(model_id: str) -> bool:
    return model_id.startswith("api:")

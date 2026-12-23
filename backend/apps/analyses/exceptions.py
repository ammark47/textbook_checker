from apps.core.exceptions import InvalidInput, StateConflict


class InvalidAnalysisConfiguration(InvalidInput):
    default_code = "invalid_configuration"


class AnalysisNotReady(StateConflict):
    default_code = "analysis_not_ready"

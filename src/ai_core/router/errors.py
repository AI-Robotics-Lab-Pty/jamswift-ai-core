from ai_core.common.error_codes import ErrorCode
from ai_core.common.exceptions import AiCoreError


class RouterError(AiCoreError):
    pass


class InferenceBusyError(RouterError):
    default_code = ErrorCode.INFERENCE_BUSY


class InferenceRecoveringError(RouterError):
    default_code = ErrorCode.INFERENCE_RECOVERING


class ModelSwitchNotAllowedError(RouterError):
    default_code = ErrorCode.MODEL_SWITCH_NOT_ALLOWED


class QueueFullError(RouterError):
    default_code = ErrorCode.QUEUE_FULL


class ShuttingDownError(RouterError):
    default_code = ErrorCode.SHUTTING_DOWN


class TaskNotFoundError(RouterError):
    default_code = ErrorCode.TASK_NOT_FOUND

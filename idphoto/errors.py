"""IDPhoto-Mini 异常体系：所有面向用户的错误都携带可展示的中文信息。"""


class IdPhotoError(Exception):
    """基础异常。"""


class InvalidInputError(IdPhotoError):
    """输入文件不合法（格式、大小、尺寸越界等）。"""


class ModelNotReadyError(IdPhotoError):
    """模型权重缺失或运行时不可用。对应 UI 的 NOT_READY 状态。"""


class ModelRuntimeError(IdPhotoError):
    """模型加载或推理过程中出现异常。"""


class FaceDetectionError(IdPhotoError):
    """人脸检测失败：无脸、多脸或检测器异常。"""


class JobCanceled(IdPhotoError):
    """任务被用户取消。"""


class JobTimeout(IdPhotoError):
    """任务超过时限。"""

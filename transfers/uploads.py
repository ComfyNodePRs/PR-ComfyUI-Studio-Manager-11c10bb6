"""Publish a streamed file only after the complete request has been received."""

from ..storage.publisher import FilePublisher
from .task import Transfer


class FileUpload(Transfer):
    def __init__(self, manager, root, path, name, body, task_id, storage):
        super().__init__(
            manager, "upload", root, path, name, "upload", task_id=task_id, body=body
        )
        self.storage = storage

    def prepare(self):
        args = self.task["root"], self.task["path"], self.task["name"]
        self.staged = (
            self.storage.upload(*args)
            if self.storage
            else FilePublisher(self.library, *args)
        )
        self.scope.callback(self.staged.close)

    def execute(self):
        self.body.receive(self.staged.stage(), self.progress)
        self.update(phase="publish")
        self.staged.publish()

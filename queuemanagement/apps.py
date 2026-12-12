from importlib import import_module

from django.apps import AppConfig


class QueuemanagementConfig(AppConfig):
    name = 'queuemanagement'

    def ready(self):
        import_module('.signals', self.name)

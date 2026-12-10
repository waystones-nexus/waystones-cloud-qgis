from qgis.core import Qgis, QgsMessageLog

LOG_TAG = "Waystones Cloud"


def log_ignored(what: str, exc: Exception) -> None:
    """Write an error the plugin carries on after to the QGIS message log
    (View > Panels > Log Messages, "Waystones Cloud" tab)."""
    QgsMessageLog.logMessage(f"{what}: {exc}", LOG_TAG, Qgis.MessageLevel.Info)

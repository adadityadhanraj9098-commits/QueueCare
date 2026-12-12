import hashlib
import logging
import math
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django.conf import settings


logger = logging.getLogger(__name__)

FEATURE_COLUMNS = (
    'department',
    'booking_hour',
    'booking_weekday',
    'patients_ahead',
    'serving_count',
    'available_doctors',
)
MODEL_PATH = (
    Path(settings.BASE_DIR) / 'ml' / 'queuecare_wait_model.pkl'
)
MODEL_SHA256 = (
    '98b3d36f46db91f6017dc4e1faf97124'
    'b936ea07a677b7b0227f4adf2dfe766f'
)
AVERAGE_CONSULTATION_MINUTES = 20
MAX_WAIT_MINUTES = Decimal('99999999.99')
RANDOM_FOREST_SOURCE = 'random_forest'
FIXED_FALLBACK_SOURCE = 'fixed_fallback'


@lru_cache(maxsize=1)
def _load_model():
    try:
        import joblib

        if not MODEL_PATH.is_file():
            raise FileNotFoundError
        digest = hashlib.sha256()
        with MODEL_PATH.open('rb') as model_file:
            for chunk in iter(lambda: model_file.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != MODEL_SHA256:
            raise ValueError('Model checksum does not match the trusted artifact.')
        return joblib.load(MODEL_PATH)
    except Exception as exc:
        logger.warning(
            'Queue wait prediction model is unavailable (%s); using fixed fallback.',
            type(exc).__name__,
        )
        return None


def _feature_values(record):
    return {
        'department': record.token.department,
        'booking_hour': record.booking_hour,
        'booking_weekday': record.booking_weekday,
        'patients_ahead': record.patients_ahead_at_booking,
        'serving_count': record.serving_count_at_booking,
        'available_doctors': record.available_doctors_at_booking,
    }


def fixed_wait_fallback(record):
    minutes = (
        record.patients_ahead_at_booking
        + record.serving_count_at_booking
    ) * AVERAGE_CONSULTATION_MINUTES
    return min(
        Decimal(max(0, minutes)),
        MAX_WAIT_MINUTES,
    ).quantize(Decimal('0.01'))


def predict_waiting_time(record):
    model = _load_model()
    if model is not None:
        try:
            import pandas as pd

            features = pd.DataFrame(
                [_feature_values(record)],
                columns=FEATURE_COLUMNS,
            )
            prediction = float(model.predict(features)[0])
            if not math.isfinite(prediction):
                raise ValueError('Model returned a non-finite prediction.')
            prediction = min(
                max(0.0, prediction),
                float(MAX_WAIT_MINUTES),
            )
            return (
                Decimal(str(prediction)).quantize(Decimal('0.01')),
                RANDOM_FOREST_SOURCE,
            )
        except Exception as exc:
            logger.warning(
                'Queue wait prediction failed (%s); using fixed fallback.',
                type(exc).__name__,
            )

    return fixed_wait_fallback(record), FIXED_FALLBACK_SOURCE

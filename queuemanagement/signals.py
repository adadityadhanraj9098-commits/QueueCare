from decimal import Decimal, ROUND_HALF_UP

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone

from .ml_service import predict_waiting_time
from .models import PatientProfile, PatientToken, QueueWaitTrainingRecord


def _booking_queue_snapshot(token):
    booking_time = timezone.now()
    return {
        'patients_ahead_at_booking': PatientToken.objects.filter(
            department=token.department,
            status='Waiting',
            created_at__lte=booking_time,
        ).count(),
        'serving_count_at_booking': PatientToken.objects.filter(
            department=token.department,
            status='Serving',
        ).count(),
        'available_doctors_at_booking': PatientProfile.objects.filter(
            role='Doctor',
            department=token.department,
            is_available=True,
        ).count(),
    }


def _record_first_serving(token, serving_at):
    elapsed_seconds = Decimal(str(
        (serving_at - token.created_at).total_seconds()
    ))
    actual_wait_minutes = (elapsed_seconds / Decimal('60')).quantize(
        Decimal('0.01'),
        rounding=ROUND_HALF_UP,
    )
    QueueWaitTrainingRecord.objects.filter(
        token_id=token.pk,
        first_served_at__isnull=True,
        actual_wait_minutes__isnull=True,
    ).update(
        first_served_at=serving_at,
        actual_wait_minutes=actual_wait_minutes,
    )


@receiver(pre_save, sender=PatientToken)
def capture_queue_wait_snapshot(sender, instance, update_fields=None, **kwargs):
    if instance._state.adding:
        instance._queue_wait_booking_snapshot = _booking_queue_snapshot(instance)
        if instance.status == 'Serving':
            instance._queue_wait_first_served_at = timezone.now()
        return

    if update_fields is not None and 'status' not in update_fields:
        return

    previous_status = sender.objects.filter(
        pk=instance.pk
    ).values_list('status', flat=True).first()
    if previous_status != 'Serving' and instance.status == 'Serving':
        instance._queue_wait_first_served_at = timezone.now()


@receiver(post_save, sender=PatientToken)
def save_queue_wait_training_record(sender, instance, created, **kwargs):
    if created:
        local_booking_time = timezone.localtime(instance.created_at)
        record = QueueWaitTrainingRecord.objects.create(
            token=instance,
            **instance._queue_wait_booking_snapshot,
            booking_hour=local_booking_time.hour,
            booking_weekday=local_booking_time.weekday(),
        )
        record.predicted_wait_minutes, record.prediction_source = (
            predict_waiting_time(record)
        )
        record.save(update_fields=[
            'predicted_wait_minutes',
            'prediction_source',
        ])
        serving_at = getattr(
            instance,
            '_queue_wait_first_served_at',
            None,
        )
        if serving_at is not None:
            serving_at = max(serving_at, instance.created_at)
            _record_first_serving(instance, serving_at)
        return

    serving_at = getattr(instance, '_queue_wait_first_served_at', None)
    if serving_at is not None:
        _record_first_serving(instance, serving_at)

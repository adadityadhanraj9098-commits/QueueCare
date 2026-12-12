from django.core.validators import MaxValueValidator
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('queuemanagement', '0009_patientprofile_is_available_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='QueueWaitTrainingRecord',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'patients_ahead_at_booking',
                    models.PositiveIntegerField(),
                ),
                (
                    'serving_count_at_booking',
                    models.PositiveIntegerField(),
                ),
                (
                    'available_doctors_at_booking',
                    models.PositiveIntegerField(),
                ),
                (
                    'booking_hour',
                    models.PositiveSmallIntegerField(
                        validators=[MaxValueValidator(23)],
                    ),
                ),
                (
                    'booking_weekday',
                    models.PositiveSmallIntegerField(
                        validators=[MaxValueValidator(6)],
                    ),
                ),
                (
                    'first_served_at',
                    models.DateTimeField(blank=True, null=True),
                ),
                (
                    'actual_wait_minutes',
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=10,
                        null=True,
                    ),
                ),
                (
                    'token',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='wait_training_record',
                        to='queuemanagement.patienttoken',
                    ),
                ),
            ],
        ),
    ]

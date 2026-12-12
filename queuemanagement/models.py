
from django.db import models, transaction
from django.db.models import Q
from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator


class PatientProfile(models.Model):

    ROLE_CHOICES = [
        ('Patient', 'Patient'),
        ('Doctor', 'Doctor'),
        ('Receptionist', 'Receptionist'),
    ]

    GENDER_CHOICES = [
        ('Male', 'Male'),
        ('Female', 'Female'),
        ('Other', 'Other'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile'
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default='Patient'
    )

    department = models.CharField(
        max_length=50,
        choices=[
            ('General Medicine', 'General Medicine'),
            ('Cardiology', 'Cardiology'),
            ('Orthopedic', 'Orthopedic'),
            ('Dermatology', 'Dermatology'),
            ('Pediatrics', 'Pediatrics'),
        ],
        blank=True
    )

    is_available = models.BooleanField(default=True)

    mobile = models.CharField(
        max_length=10,
        blank=True
    )

    date_of_birth = models.DateField(
        null=True,
        blank=True
    )

    gender = models.CharField(
        max_length=10,
        choices=GENDER_CHOICES,
        blank=True
    )

    address = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.role}"


class PatientToken(models.Model):

    DEPARTMENT_CHOICES = [
        ('General Medicine', 'General Medicine'),
        ('Cardiology', 'Cardiology'),
        ('Orthopedic', 'Orthopedic'),
        ('Dermatology', 'Dermatology'),
        ('Pediatrics', 'Pediatrics'),
    ]

    STATUS_CHOICES = [
        ('Waiting', 'Waiting'),
        ('Serving', 'Serving'),
        ('Completed', 'Completed'),
        ('Skipped', 'Skipped'),
        ('Cancelled', 'Cancelled'),
    ]

    token_number = models.PositiveIntegerField(null=True, blank=True)

    patient_name = models.CharField(max_length=100)

    mobile = models.CharField(max_length=10)

    user = models.ForeignKey(
    User,
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name='patient_tokens'
)

    department = models.CharField(
        max_length=50,
        choices=DEPARTMENT_CHOICES
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='Waiting'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['department', 'token_number'],
                name='unique_department_token'
            ),
            models.UniqueConstraint(
                fields=['department'],
                condition=Q(status='Serving'),
                name='one_serving_token_per_department',
            ),
        ]

        ordering = ['token_number']

    def save(self, *args, **kwargs):
        if self.token_number is None:
            with transaction.atomic():
                last_token = PatientToken.objects.select_for_update().filter(
                    department=self.department
                ).order_by('-token_number').first()
                self.token_number = (
                    last_token.token_number if last_token else 0
                ) + 1
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.department} - Token {self.token_number} - {self.patient_name}"

class PatientNotification(models.Model):

    NOTIFICATION_TYPES = [
        ('Booked', 'Booked'),
        ('Approaching', 'Approaching'),
        ('Serving', 'Serving'),
        ('Completed', 'Completed'),
        ('Skipped', 'Skipped'),
        ('Cancelled', 'Cancelled'),
        ('NewPatient', 'New patient registered'),
        ('NewToken', 'New token booked'),
        ('QueueUpdated', 'Queue updated'),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications'
    )

    token = models.ForeignKey(
        PatientToken,
        on_delete=models.CASCADE,
        related_name='notifications',
        null=True,
        blank=True
    )

    dedupe_key = models.CharField(max_length=100)

    notification_type = models.CharField(
        max_length=20,
        choices=NOTIFICATION_TYPES
    )

    message = models.CharField(max_length=255)

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

        constraints = [
            models.UniqueConstraint(
                fields=['user', 'dedupe_key'],
                name='unique_user_notification_key'
            )
        ]

    def __str__(self):
        return f"{self.user.username} - {self.notification_type}"


class QueueWaitTrainingRecord(models.Model):
    PREDICTION_SOURCE_CHOICES = [
        ('random_forest', 'Random Forest'),
        ('fixed_fallback', 'Fixed estimate fallback'),
    ]

    token = models.OneToOneField(
        PatientToken,
        on_delete=models.CASCADE,
        related_name='wait_training_record',
    )
    patients_ahead_at_booking = models.PositiveIntegerField()
    serving_count_at_booking = models.PositiveIntegerField()
    available_doctors_at_booking = models.PositiveIntegerField()
    booking_hour = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(23)],
    )
    booking_weekday = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(6)],
    )
    first_served_at = models.DateTimeField(null=True, blank=True)
    actual_wait_minutes = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    predicted_wait_minutes = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    prediction_source = models.CharField(
        max_length=20,
        choices=PREDICTION_SOURCE_CHOICES,
        default='fixed_fallback',
    )

    def __str__(self):
        return f'Wait training record for token {self.token_id}'

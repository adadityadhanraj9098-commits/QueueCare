
from django.db import models
from django.db.models import Max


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
    ]

    token_number = models.PositiveIntegerField(null=True, blank=True)

    patient_name = models.CharField(max_length=100)

    mobile = models.CharField(max_length=10)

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
            )
        ]

        ordering = ['token_number']

    def save(self, *args, **kwargs):

        if self.token_number is None:
            last_token = PatientToken.objects.filter(
                department=self.department
            ).aggregate(
                Max('token_number')
            )['token_number__max']

            self.token_number = (last_token or 0) + 1

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.department} - Token {self.token_number} - {self.patient_name}"

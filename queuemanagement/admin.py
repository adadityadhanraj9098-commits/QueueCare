
from django.contrib import admin
from .models import PatientToken, PatientProfile, PatientNotification


@admin.register(PatientToken)
class PatientTokenAdmin(admin.ModelAdmin):

    list_display = (
        'token_number',
        'patient_name',
        'mobile',
        'department',
        'status',
        'created_at'
    )

    list_filter = ('department', 'status')

    search_fields = ('patient_name', 'mobile')

    ordering = ('token_number',)


@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):

    list_display = (
        'user',
        'role',
        'department',
        'is_available',
        'mobile',
        'gender',
        'created_at'
    )

    list_filter = ('role', 'department', 'is_available', 'gender')

    search_fields = (
        'user__username',
        'user__first_name',
        'mobile'
    )

    ordering = ('-created_at',)


@admin.register(PatientNotification)
class PatientNotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'notification_type', 'token', 'is_read', 'created_at')
    list_filter = ('notification_type', 'is_read', 'created_at')
    search_fields = ('user__username', 'message')
    readonly_fields = ('created_at',)

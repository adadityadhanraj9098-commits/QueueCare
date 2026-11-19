
from django.contrib import admin
from .models import PatientToken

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

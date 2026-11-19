
from django import forms
from .models import PatientToken
import re


class PatientTokenForm(forms.ModelForm):

    class Meta:
        model = PatientToken
        fields = ['patient_name', 'mobile', 'department']

        widgets = {
            'patient_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Enter your full name'
            }),

            'mobile': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Enter 10 digit mobile number',
                'maxlength': '10',
                'minlength': '10',
                'inputmode': 'numeric'
            }),

            'department': forms.Select(attrs={
                'class': 'form-control'
            }),
        }

    def clean_patient_name(self):
        name = self.cleaned_data.get('patient_name')

        if not name.strip():
            raise forms.ValidationError(
                "Please enter patient name."
            )

        return name.strip()

    def clean_mobile(self):
        mobile = self.cleaned_data.get('mobile')

        if not re.fullmatch(r'[6-9][0-9]{9}', mobile):
            raise forms.ValidationError(
                "Please enter a valid 10-digit mobile number."
            )

        return mobile

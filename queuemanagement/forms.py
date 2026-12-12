
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import PatientToken, PatientProfile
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
            raise forms.ValidationError("Please enter patient name.")
        return name.strip()

    def clean_mobile(self):
        mobile = self.cleaned_data.get('mobile')
        if not re.fullmatch(r'[6-9][0-9]{9}', mobile):
            raise forms.ValidationError(
                "Please enter a valid 10-digit mobile number."
            )
        return mobile


class ReceptionistBookingForm(PatientTokenForm):
    WALK_IN_VALUE = 'walk_in'

    patient_account = forms.ChoiceField(
        choices=(
            ('', 'Select Patient Account'),
            (WALK_IN_VALUE, 'Walk-in / No Account'),
        ),
        required=True,
        label='Patient account',
        help_text=(
            'Choose an existing account to link this token, or explicitly '
            'select Walk-in / No Account.'
        ),
        error_messages={
            'required': (
                'Select a patient account or choose Walk-in / No Account.'
            ),
        },
        widget=forms.Select(attrs={'class': 'form-control'})
    )

    class Meta(PatientTokenForm.Meta):
        fields = ['patient_account', 'patient_name', 'mobile', 'department']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        patient_accounts = User.objects.filter(
            profile__role='Patient'
        ).select_related('profile').order_by('first_name', 'username')
        self.fields['patient_account'].choices = [
            ('', 'Select Patient Account'),
            (self.WALK_IN_VALUE, 'Walk-in / No Account'),
            *[
                (str(account.pk), self._patient_account_label(account))
                for account in patient_accounts
            ],
        ]
        self.fields['patient_name'].required = False
        self.fields['mobile'].required = False

    @staticmethod
    def _patient_account_label(account):
        name = account.get_full_name().strip()
        return f'{name} (@{account.username})' if name else f'@{account.username}'

    def clean_patient_account(self):
        account_id = self.cleaned_data.get('patient_account')
        if account_id == self.WALK_IN_VALUE:
            return None
        if not account_id:
            raise forms.ValidationError(
                'Select a patient account or choose Walk-in / No Account.'
            )
        try:
            return User.objects.get(
                pk=account_id,
                profile__role='Patient',
            )
        except (User.DoesNotExist, TypeError, ValueError):
            raise forms.ValidationError(
                'Select an existing patient account.'
            )

    def clean_patient_name(self):
        name = (self.cleaned_data.get('patient_name') or '').strip()
        account_value = self.data.get(self.add_prefix('patient_account'))
        if not name and account_value in ('', None, self.WALK_IN_VALUE):
            raise forms.ValidationError('Please enter patient name.')
        return name

    def clean_mobile(self):
        mobile = (self.cleaned_data.get('mobile') or '').strip()
        account_value = self.data.get(self.add_prefix('patient_account'))
        if not mobile and account_value in ('', None, self.WALK_IN_VALUE):
            raise forms.ValidationError(
                'Please enter a mobile number for a walk-in patient.'
            )
        if mobile and not re.fullmatch(r'[6-9][0-9]{9}', mobile):
            raise forms.ValidationError(
                'Please enter a valid 10-digit mobile number.'
            )
        return mobile

    def clean(self):
        cleaned_data = super().clean()
        account = cleaned_data.get('patient_account')
        if account:
            cleaned_data['patient_name'] = (
                account.get_full_name().strip() or account.username
            )
            cleaned_data['mobile'] = account.profile.mobile
        return cleaned_data

    def save(self, commit=True):
        token = super().save(commit=False)
        token.user = self.cleaned_data.get('patient_account')
        if commit:
            token.save()
        return token


class PatientRegistrationForm(UserCreationForm):

    first_name = forms.CharField(max_length=50, widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter first name'
    }))

    last_name = forms.CharField(max_length=50, required=False, widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter last name'
    }))

    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter email address'
    }))

    mobile = forms.CharField(max_length=10, widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter mobile number',
        'maxlength': '10',
        'inputmode': 'numeric'
    }))

    class Meta:
        model = User
        fields = [
            'username', 'first_name', 'last_name',
            'email', 'password1', 'password2'
        ]

        widgets = {
            'username': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Choose username'
            })
        }

    def clean_mobile(self):
        mobile = self.cleaned_data.get('mobile')
        if not re.fullmatch(r'[6-9][0-9]{9}', mobile):
            raise forms.ValidationError(
                "Enter a valid 10-digit mobile number."
            )
        return mobile

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "This email is already registered."
            )
        return email


class PatientProfileForm(forms.ModelForm):

    first_name = forms.CharField(max_length=50, widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter first name'
    }))

    last_name = forms.CharField(max_length=50, required=False, widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter last name'
    }))

    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter email address'
    }))

    class Meta:
        model = PatientProfile
        fields = ['mobile', 'date_of_birth', 'gender', 'address']

        widgets = {
            'mobile': forms.TextInput(attrs={
                'class': 'form-control',
                'maxlength': '10',
                'placeholder': 'Enter mobile number'
            }),
            'date_of_birth': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date'
            }),
            'gender': forms.Select(attrs={
                'class': 'form-control'
            }),
            'address': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Enter your address'
            })
        }

    def clean_mobile(self):
        mobile = self.cleaned_data.get('mobile')
        if not re.fullmatch(r'[6-9][0-9]{9}', mobile):
            raise forms.ValidationError(
                "Enter a valid 10-digit mobile number."
            )
        return mobile

    def clean_email(self):
        email = self.cleaned_data.get('email')
        current_user = self.instance.user

        if User.objects.filter(email__iexact=email).exclude(
            pk=current_user.pk
        ).exists():
            raise forms.ValidationError(
                "This email is already registered."
            )
        return email

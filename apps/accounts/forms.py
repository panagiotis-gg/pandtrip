from django.contrib.auth.forms import BaseUserCreationForm, UserChangeForm

from .models import User, normalize_email


class NormalizedEmailMixin:
    def clean_email(self):
        return normalize_email(self.cleaned_data["email"])


class AdminUserCreationForm(NormalizedEmailMixin, BaseUserCreationForm):
    class Meta:
        model = User
        fields = ("email", "display_name")


class AdminUserChangeForm(NormalizedEmailMixin, UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"

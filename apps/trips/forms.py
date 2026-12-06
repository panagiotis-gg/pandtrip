from django import forms
from django.utils.translation import gettext_lazy as _


class DateInput(forms.DateInput):
    """The phone's own date picker. It always sends dates as year-month-day."""

    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class StopFields(forms.Form):
    city_name = forms.CharField(label=_("city"), max_length=100)
    country = forms.CharField(label=_("country"), max_length=100, required=False)
    starts_on = forms.DateField(label=_("from"), widget=DateInput())
    ends_on = forms.DateField(label=_("until"), widget=DateInput())

    def clean(self):
        cleaned = super().clean()
        starts_on, ends_on = cleaned.get("starts_on"), cleaned.get("ends_on")
        if starts_on and ends_on and ends_on < starts_on:
            self.add_error("ends_on", _("The end date can't be before the start date."))
        return cleaned

    def stop_fields(self):
        return {
            key: self.cleaned_data[key] for key in ("city_name", "country", "starts_on", "ends_on")
        }


class NewTripForm(StopFields):
    name = forms.CharField(label=_("trip name"), max_length=100)

    field_order = ["name", "city_name", "country", "starts_on", "ends_on"]


class StopForm(StopFields):
    version = forms.IntegerField(widget=forms.HiddenInput, required=False)


class RenameTripForm(forms.Form):
    name = forms.CharField(label=_("trip name"), max_length=100)
    version = forms.IntegerField(widget=forms.HiddenInput)


class VersionForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)

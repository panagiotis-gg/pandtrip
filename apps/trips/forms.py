from django import forms
from django.utils.formats import date_format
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


class TimeInput(forms.TimeInput):
    """The phone's own time picker."""

    input_type = "time"

    def __init__(self, **kwargs):
        super().__init__(format="%H:%M", **kwargs)


class SavedPlaceChoice(forms.ModelChoiceField):
    def label_from_instance(self, saved):
        place = saved.place
        return f"{place.display_name} · {place.locality}" if place.locality else place.display_name


class AddItemForm(forms.Form):
    saved_place = SavedPlaceChoice(
        label=_("place"), queryset=None, required=False, empty_label=_("Choose a saved place")
    )
    title = forms.CharField(
        label=_("or something else"),
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("Lunch, hotel check-in…")}),
    )
    starts_at = forms.TimeField(label=_("from"), widget=TimeInput())
    ends_at = forms.TimeField(
        label=_("until"),
        widget=TimeInput(),
        required=False,
        help_text=_("Leave empty for a usual visit: an hour, two for museums."),
    )
    note = forms.CharField(
        label=_("note"), widget=forms.Textarea(attrs={"rows": 2}), required=False
    )

    def __init__(self, *args, saved_places, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["saved_place"].queryset = saved_places

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("saved_place") and not cleaned.get("title", "").strip():
            raise forms.ValidationError(_("Choose a place or write what it is."))
        return cleaned


class EditItemForm(forms.Form):
    date = forms.TypedChoiceField(label=_("day"), coerce=lambda value: value)
    starts_at = forms.TimeField(label=_("from"), widget=TimeInput())
    ends_at = forms.TimeField(label=_("until"), widget=TimeInput())
    title = forms.CharField(label=_("title"), max_length=200, required=False)
    note = forms.CharField(
        label=_("note"), widget=forms.Textarea(attrs={"rows": 2}), required=False
    )
    version = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, days, has_place, **kwargs):
        super().__init__(*args, **kwargs)
        self.days = {day.isoformat(): day for day in days}
        self.fields["date"].choices = [
            (key, date_format(day, "D j M")) for key, day in self.days.items()
        ]
        if has_place:
            del self.fields["title"]

    def clean_date(self):
        return self.days[self.cleaned_data["date"]]

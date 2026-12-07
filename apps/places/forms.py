from django import forms
from django.utils.translation import gettext_lazy as _

from . import maplinks
from .models import Category, SavedPlace
from .services import CHOOSABLE_STATUSES


class SearchForm(forms.Form):
    q = forms.CharField(
        label=_("What"),
        max_length=200,
        widget=forms.TextInput(
            attrs={"placeholder": _("A café, a museum, a street…"), "enterkeyhint": "search"}
        ),
    )
    near = forms.CharField(label=_("Where"), max_length=100, required=False)


class OwnPlaceForm(forms.Form):
    name = forms.CharField(label=_("name"), max_length=200)
    category = forms.ChoiceField(label=_("category"), choices=Category.choices)
    locality = forms.CharField(label=_("city"), max_length=100, required=False)
    country = forms.CharField(label=_("country"), max_length=100, required=False)
    address = forms.CharField(label=_("address"), max_length=300, required=False)
    note = forms.CharField(
        label=_("note"), widget=forms.Textarea(attrs={"rows": 2}), required=False
    )


class DetailsForm(forms.Form):
    category = forms.ChoiceField(label=_("category"), choices=Category.choices)
    must_see = forms.BooleanField(label=_("must see"), required=False)
    tags = forms.CharField(
        label=_("tags"),
        max_length=500,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("breakfast, rainy day")}),
        help_text=_("Separate them with commas."),
    )
    note = forms.CharField(
        label=_("note"), widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    version = forms.IntegerField(widget=forms.HiddenInput)


class StatusForm(forms.Form):
    status = forms.ChoiceField(
        choices=[(s.value, s.label) for s in SavedPlace.Status if s in CHOOSABLE_STATUSES]
    )
    version = forms.IntegerField()


class VersionForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)


def expand_short_link(text):
    """Swap a phone's short Google Maps link (maps.app.goo.gl) for the long one it stands for,
    which holds the coordinates."""
    link = maplinks.find_link(text)
    if not link or not maplinks.is_short(link):
        return text
    try:
        return maplinks.expand(link)
    except maplinks.Unavailable as error:
        raise forms.ValidationError(
            _("That link couldn't be opened just now. Try again, or copy the numbers instead.")
        ) from error


class PositionForm(forms.Form):
    coordinates = forms.CharField(
        label=_("position"),
        max_length=500,
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "37.9715, 23.7257", "inputmode": "text", "autocomplete": "off"}
        ),
        help_text=_(
            "Paste a Google Maps link (Share → Copy link), or the numbers that appear when you "
            "touch and hold a spot in Google Maps."
        ),
    )
    locality = forms.CharField(label=_("city"), max_length=100, required=False)
    version = forms.IntegerField(widget=forms.HiddenInput)

    def clean_coordinates(self):
        return expand_short_link(self.cleaned_data["coordinates"])

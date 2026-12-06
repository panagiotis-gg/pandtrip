from django import forms
from django.utils.translation import gettext_lazy as _

from .takeout import MAX_UPLOAD_BYTES


class UploadForm(forms.Form):
    file = forms.FileField(
        label=_("File"),
        widget=forms.ClearableFileInput(attrs={"accept": ".zip,.csv,.json,.geojson"}),
    )
    city_hint = forms.CharField(
        label=_("city"),
        max_length=100,
        required=False,
        help_text=_("Where most of these places are. It helps find entries that have no map pin."),
    )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError(_("The file is too big. The limit is 20 MB."))
        return upload

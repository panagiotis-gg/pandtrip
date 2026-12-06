from django.contrib import admin

from .models import City


# Only cities: they hold no personal data. Trips and their members stay out of the admin site, so
# staff can't browse other people's travel plans.
@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ("name_el", "name_en", "country")
    search_fields = ("name_el", "name_en", "country")

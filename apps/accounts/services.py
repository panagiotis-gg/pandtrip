def update_profile(user, *, display_name, locale):
    user.display_name = display_name
    user.locale = locale
    user.save(update_fields=["display_name", "locale"])
    return user

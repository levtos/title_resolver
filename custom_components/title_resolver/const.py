"""Home Assistant identifiers for Title Resolver."""

DOMAIN = "title_resolver"
NETFLIX = "netflix"
APPLE_TV = "apple_tv"
LIVE_TV = "live_tv"
CONF_LIVE_TV_ENTITY = "live_tv_entity"
CONF_COOKIE = "netflix_cookie"
CONF_PROFILE = "profile"
CONF_PROFILE_ID = "profile_id"
# Missing means yes: every entry from before 0.12.0 has a Netflix session.
CONF_USE_NETFLIX = "use_netflix"
CONF_REFERENCE_ENTITY = "reference_entity"
CONF_EXCLUSIVE_PROFILE = "exclusive_profile"
CONF_MENU_POLL = "menu_poll_seconds"
CONF_PLAYING_POLL = "playing_poll_seconds"
CONF_HOLD = "hold_seconds"
CONF_NETFLIX_INSIGHTS = "netflix_insights"
CONF_TMDB_TOKEN = "tmdb_token"
CONF_REMOVE_TMDB_TOKEN = "remove_tmdb_token"
DEFAULT_MENU_POLL = 10
DEFAULT_PLAYING_POLL = 5
DEFAULT_HOLD = 180

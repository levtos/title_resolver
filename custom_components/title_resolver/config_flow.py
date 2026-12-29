"""Set up with or without a Netflix web session."""

from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_COOKIE,
    CONF_EXCLUSIVE_PROFILE,
    CONF_HOLD,
    CONF_LIVE_TV_ENTITY,
    CONF_MENU_POLL,
    CONF_NETFLIX_INSIGHTS,
    CONF_PLAYING_POLL,
    CONF_PROFILE,
    CONF_PROFILE_ID,
    CONF_REFERENCE_ENTITY,
    CONF_REMOVE_TMDB_TOKEN,
    CONF_TMDB_TOKEN,
    CONF_USE_NETFLIX,
    DEFAULT_HOLD,
    DEFAULT_MENU_POLL,
    DEFAULT_PLAYING_POLL,
    DOMAIN,
    NETFLIX,
)
from .live_tv import TV_PLATFORMS
from .netflix import (
    NetflixAuthError,
    NetflixClient,
    NetflixError,
    NetflixRateLimit,
    NetflixResponseError,
    Profile,
    normalize_cookie,
)
from .tmdb import ATTRIBUTION, TOKEN, TmdbAuthError, TmdbClient, TmdbError

TITLE = "Title Resolver"
# Options that mean nothing without Netflix.
NETFLIX_OPTIONS = (
    CONF_EXCLUSIVE_PROFILE,
    CONF_NETFLIX_INSIGHTS,
    CONF_MENU_POLL,
    CONF_PLAYING_POLL,
)


class TitleResolverFlow(ConfigFlow, domain=DOMAIN):
    """Set up once; Netflix is a choice, not a requirement."""

    VERSION = 1

    def __init__(self) -> None:
        self._pending: tuple[Profile, str] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        return ReferenceOptions()

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Ask first whether Netflix is wanted at all."""
        await self.async_set_unique_id(NETFLIX)
        self._abort_if_unique_id_configured()
        return self.async_show_menu(
            step_id="user", menu_options=["netflix", "without_netflix"]
        )

    async def async_step_netflix(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Read the session for a new setup, a later addition or a renewal."""
        return await self._async_session_form("netflix", user_input)

    async def async_step_without_netflix(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=TITLE, data={CONF_USE_NETFLIX: False})

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Add Netflix, or renew or remove it."""
        if not self._get_reconfigure_entry().data.get(CONF_USE_NETFLIX, True):
            return await self.async_step_netflix()
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["netflix", "remove_netflix"]
        )

    async def async_step_remove_netflix(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="remove_netflix", data_schema=vol.Schema({})
            )
        entry = self._get_reconfigure_entry()
        return self.async_update_reload_and_abort(
            entry,
            title=TITLE,
            data={CONF_USE_NETFLIX: False},
            options={
                key: value
                for key, value in entry.options.items()
                if key not in NETFLIX_OPTIONS
            },
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Renew the stored Netflix cookies through Home Assistant."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Validate replacement cookies for the configured profile."""
        return await self._async_session_form("reauth_confirm", user_input)

    async def _async_session_form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                cookie = normalize_cookie(user_input[CONF_COOKIE])
            except ValueError:
                errors[CONF_COOKIE] = "invalid_cookie"
            else:
                session = async_create_clientsession(
                    self.hass, auto_cleanup=False, cookie_jar=DummyCookieJar()
                )
                client = NetflixClient(session, cookie)
                try:
                    profile = await client.profile()
                    if entry := self._renewed_entry():
                        expected = entry.data.get(CONF_PROFILE_ID)
                        if expected is not None and expected != profile.guid:
                            return self.async_abort(reason="wrong_profile")
                    await client.history(profile.guid)
                except NetflixAuthError:
                    errors["base"] = "invalid_auth"
                except NetflixResponseError:
                    errors["base"] = "unsupported_response"
                except NetflixRateLimit:
                    errors["base"] = "rate_limited"
                except NetflixError:
                    errors["base"] = "cannot_connect"
                else:
                    if entry := self._renewed_entry():
                        return self.async_update_reload_and_abort(
                            entry, data=self._entry_data(profile, cookie)
                        )
                    self._pending = (profile, cookie)
                    return await self.async_step_profile()
                finally:
                    session.detach()

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_COOKIE): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    def _renewed_entry(self) -> ConfigEntry | None:
        """Return the entry whose Netflix session is being replaced."""
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            if entry.data.get(CONF_USE_NETFLIX, True):
                return entry
        return None

    async def async_step_profile(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm the profile actually authenticated by Netflix."""
        assert self._pending is not None
        profile, cookie = self._pending
        if user_input is not None:
            title = f"Title Resolver Netflix ({profile.name})"
            data = self._entry_data(profile, cookie)
            if self.source == SOURCE_RECONFIGURE:
                self._pending = None
                return self.async_update_reload_and_abort(
                    self._get_reconfigure_entry(), title=title, data=data
                )
            self._abort_if_unique_id_configured()
            self._pending = None
            return self.async_create_entry(title=title, data=data)
        return self.async_show_form(
            step_id="profile",
            data_schema=vol.Schema({}),
            description_placeholders={"profile": profile.name},
        )

    @staticmethod
    def _entry_data(profile: Profile, cookie: str) -> dict[str, str]:
        return {
            CONF_COOKIE: cookie,
            CONF_PROFILE: profile.name,
            CONF_PROFILE_ID: profile.guid,
        }


class ReferenceOptions(OptionsFlowWithReload):
    """Choose the playback reference, the hold time and the TMDB access."""

    async def _token_error(self, token: str) -> str | None:
        """Reject only a token that is wrong, not one TMDB cannot check now."""
        if not TOKEN.fullmatch(token):
            return "invalid_tmdb_token"
        try:
            await TmdbClient(async_get_clientsession(self.hass), token).check()
        except TmdbAuthError:
            return "invalid_tmdb_token"
        except TmdbError:
            pass
        return None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        registry = er.async_get(self.hass)
        netflix = self.config_entry.data.get(CONF_USE_NETFLIX, True)
        if user_input is not None:
            reference = user_input.get(CONF_REFERENCE_ENTITY)
            registered = registry.async_get(reference) if reference else None
            if registered and registered.platform == DOMAIN:
                errors[CONF_REFERENCE_ENTITY] = "self_reference"
            if television := user_input.get(CONF_LIVE_TV_ENTITY):
                registered = registry.async_get(television)
                if not registered or registered.platform not in TV_PLATFORMS:
                    errors[CONF_LIVE_TV_ENTITY] = "not_webostv"
            data = dict(user_input)
            remove = data.pop(CONF_REMOVE_TMDB_TOKEN, False)
            token = data.pop(CONF_TMDB_TOKEN, "").strip()
            if remove:
                token = ""
            elif not token:
                token = self.config_entry.options.get(CONF_TMDB_TOKEN, "")
            elif not errors and (error := await self._token_error(token)):
                errors[CONF_TMDB_TOKEN] = error
            if not errors:
                if token:
                    data[CONF_TMDB_TOKEN] = token
                return self.async_create_entry(title="", data=data)
        selector = EntitySelector(
            EntitySelectorConfig(
                domain="media_player",
                exclude_entities=[
                    entity.entity_id
                    for entity in registry.entities.values()
                    if entity.platform == DOMAIN
                ],
            )
        )
        schema = self.add_suggested_values_to_schema(
            vol.Schema(
                {
                    vol.Optional(CONF_REFERENCE_ENTITY): selector,
                    vol.Optional(CONF_LIVE_TV_ENTITY): EntitySelector(
                        EntitySelectorConfig(
                            filter=[
                                {"domain": "media_player", "integration": platform}
                                for platform in TV_PLATFORMS
                            ]
                        )
                    ),
                    vol.Optional(
                        CONF_EXCLUSIVE_PROFILE, default=False
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_NETFLIX_INSIGHTS, default=True
                    ): BooleanSelector(),
                    vol.Optional(CONF_MENU_POLL): NumberSelector(
                        NumberSelectorConfig(
                            min=10, max=300, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                    vol.Optional(CONF_PLAYING_POLL): NumberSelector(
                        NumberSelectorConfig(
                            min=5, max=300, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                    vol.Optional(CONF_HOLD): NumberSelector(
                        NumberSelectorConfig(
                            min=60, max=600, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                    vol.Optional(CONF_TMDB_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                    vol.Optional(
                        CONF_REMOVE_TMDB_TOKEN, default=False
                    ): BooleanSelector(),
                }
            ),
            {
                CONF_HOLD: DEFAULT_HOLD,
                CONF_MENU_POLL: DEFAULT_MENU_POLL,
                CONF_PLAYING_POLL: DEFAULT_PLAYING_POLL,
                **{
                    key: value
                    # The stored token must never travel back to the browser.
                    for key, value in self.config_entry.options.items()
                    if key != CONF_TMDB_TOKEN
                },
            },
        )
        if not netflix:
            schema = vol.Schema(
                {
                    key: value
                    for key, value in schema.schema.items()
                    if key.schema not in NETFLIX_OPTIONS
                }
            )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders={"tmdb_notice": ATTRIBUTION},
        )

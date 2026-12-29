"""Import a Netflix web session into the Home Assistant config entry."""

from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import (
    SOURCE_REAUTH,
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
    DEFAULT_HOLD,
    DEFAULT_MENU_POLL,
    DEFAULT_PLAYING_POLL,
    DOMAIN,
    NETFLIX,
)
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


class TitleResolverFlow(ConfigFlow, domain=DOMAIN):
    """Validate the session and confirm its Netflix profile."""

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
        """Start the single-profile setup."""
        await self.async_set_unique_id(NETFLIX)
        self._abort_if_unique_id_configured()
        return await self._async_session_form("user", user_input)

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
                    if self.source == SOURCE_REAUTH:
                        expected = self._get_reauth_entry().data.get(CONF_PROFILE_ID)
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
                    if self.source == SOURCE_REAUTH:
                        return self.async_update_reload_and_abort(
                            self._get_reauth_entry(),
                            data=self._entry_data(profile, cookie),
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

    async def async_step_profile(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm the profile actually authenticated by Netflix."""
        assert self._pending is not None
        profile, cookie = self._pending
        if user_input is not None:
            self._abort_if_unique_id_configured()
            self._pending = None
            return self.async_create_entry(
                title=f"Title Resolver Netflix ({profile.name})",
                data=self._entry_data(profile, cookie),
            )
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
        if user_input is not None:
            reference = user_input.get(CONF_REFERENCE_ENTITY)
            registered = registry.async_get(reference) if reference else None
            if registered and registered.platform == DOMAIN:
                errors[CONF_REFERENCE_ENTITY] = "self_reference"
            if television := user_input.get(CONF_LIVE_TV_ENTITY):
                registered = registry.async_get(television)
                if not registered or registered.platform != "webostv":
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
                            filter={
                                "domain": "media_player",
                                "integration": "webostv",
                            }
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
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders={"tmdb_notice": ATTRIBUTION},
        )

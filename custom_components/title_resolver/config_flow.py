"""Import a Netflix web session into the Home Assistant config entry."""

from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import CONF_COOKIE, CONF_PROFILE, CONF_PROFILE_ID, DOMAIN, NETFLIX
from .netflix import (
    NetflixAuthError,
    NetflixClient,
    NetflixError,
    NetflixRateLimit,
    NetflixResponseError,
    Profile,
    normalize_cookie,
)


class TitleResolverFlow(ConfigFlow, domain=DOMAIN):
    """Validate the session and confirm its Netflix profile."""

    VERSION = 1

    def __init__(self) -> None:
        self._pending: tuple[Profile, str] | None = None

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

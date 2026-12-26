from uuid import UUID

from backend.auth_client import fetch_campaign_scopes
from backend.engagement.models import Campaign


def campaign_membership(campaigns: list[Campaign]) -> dict[UUID, set[UUID]]:
    authorized = [(campaign.owner_id, campaign.scope) for campaign in campaigns
                  if campaign.owner_id is not None and campaign.scope in ("assigned", "club")]
    memberships = fetch_campaign_scopes(authorized)
    return {campaign.id: memberships.get((campaign.owner_id, campaign.scope)) or set() for campaign in campaigns}

import { apiRequest } from './http';

export interface UserResourceScope {
  id?: string;
  user_id?: string;
  resource_type: string;
  scope_type: string;
  scope_id: string;
  actions: string[];
  actions_json?: string;
}

export interface UserScopeTarget {
  id: string;
  username: string;
  tenant_id: string;
  scope_mode: string;
}

export async function getUserResourceScopes(userId: string): Promise<{ target: UserScopeTarget; items: UserResourceScope[] }> {
  return apiRequest<{ target: UserScopeTarget; items: UserResourceScope[] }>(
    `/api/users/${encodeURIComponent(userId)}/resource-scopes`,
  );
}

export async function replaceUserResourceScopes(userId: string, scopes: UserResourceScope[]): Promise<UserResourceScope[]> {
  const response = await apiRequest<{ items: UserResourceScope[] }>(
    `/api/users/${encodeURIComponent(userId)}/resource-scopes`,
    { method: 'PUT', body: JSON.stringify({ scopes }) },
  );
  return response.items;
}

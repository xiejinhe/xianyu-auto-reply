import { getApiClient } from './client';

export interface OwnedTicket {
  id: number;
  account_id: string;
  template_name: string;
  day: string;
  day_num: number;
  tier: string;
  face_value: number;
  section: string;
  row: string;
  cost_price: number;
  sale_price: number;
  qty: number;
  status: 'available' | 'sold';
  item_id: string;
  note: string;
}

export interface OwnedTicketInput {
  // 公共池：账号和模板都可留空
  account_id?: string;
  template_name?: string;
  day: string;
  tier: string;
  face_value: number;
  section: string;
  row: string;
  cost_price: number;
  sale_price: number;
  qty: number;
  status: 'available' | 'sold';
  item_id: string;
  note: string;
}

export async function listOwnedTickets(accountId?: string): Promise<OwnedTicket[]> {
  const client = await getApiClient();
  const q = accountId ? `?account_id=${encodeURIComponent(accountId)}` : '';
  const { data } = (await (client.GET as any)(`/api/v1/owned-tickets${q}`)) as {
    data?: { success: boolean; data: OwnedTicket[] };
  };
  return data?.data ?? [];
}

export async function createOwnedTicket(input: OwnedTicketInput): Promise<void> {
  const client = await getApiClient();
  await (client.POST as any)('/api/v1/owned-tickets', { body: input });
}

export async function deleteOwnedTicket(id: number): Promise<void> {
  const client = await getApiClient();
  await (client.DELETE as any)(`/api/v1/owned-tickets/${id}`);
}

export async function restockOwnedTicket(id: number, qty = 1): Promise<void> {
  const client = await getApiClient();
  await (client.POST as any)(`/api/v1/owned-tickets/${id}/restock?qty=${qty}`, { body: {} });
}

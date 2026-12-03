import { useState, useCallback, useEffect } from 'react';
import {
  View, Text, StyleSheet, FlatList, RefreshControl, Pressable,
  ScrollView, TextInput, Modal, useColorScheme, ActivityIndicator, Alert,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useFocusEffect } from '@react-navigation/native';
import { Card, EmptyState, Badge } from '@/components/ui';
import { Ticket, Plus, Trash2, PackagePlus } from 'lucide-react-native';
import { colors, spacing, typography, radius } from '@/lib/theme';
import {
  listOwnedTickets, createOwnedTicket, deleteOwnedTicket, restockOwnedTicket,
  type OwnedTicket,
} from '@/api/wrappers/owned-tickets';
import { getAccountOptions, type AccountOption } from '@/api/wrappers/accounts';

type FormState = {
  account_id: string; template_name: string; day: string; tier: string;
  face_value: string; section: string; row: string; cost_price: string;
  sale_price: string; qty: string; item_id: string; note: string;
};

const emptyForm = (accountId: string): FormState => ({
  account_id: accountId, template_name: '', day: '', tier: '', face_value: '',
  section: '', row: '', cost_price: '', sale_price: '', qty: '1', item_id: '', note: '',
});

export default function OwnedTicketsScreen() {
  const scheme = useColorScheme();
  const c = colors[scheme === 'dark' ? 'dark' : 'light'];
  const [tickets, setTickets] = useState<OwnedTicket[]>([]);
  const [accounts, setAccounts] = useState<AccountOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [form, setForm] = useState<FormState>(emptyForm(''));
  const [saving, setSaving] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [list, accs] = await Promise.all([
        listOwnedTickets(),
        getAccountOptions().catch(() => [] as AccountOption[]),
      ]);
      setTickets(list);
      setAccounts(accs);
    } catch (e) {
      Alert.alert('加载失败', String(e));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(useCallback(() => { load(true); }, [load]));

  const openAdd = () => {
    setForm(emptyForm(accounts[0]?.id || ''));
    setModalOpen(true);
  };

  const save = async () => {
    if (!form.account_id || !form.template_name.trim() || !form.sale_price) {
      Alert.alert('必填', '账号、模板、对客售价必填');
      return;
    }
    setSaving(true);
    try {
      await createOwnedTicket({
        account_id: form.account_id, template_name: form.template_name.trim(),
        day: form.day.trim(), tier: form.tier.trim(), face_value: Number(form.face_value) || 0,
        section: form.section.trim(), row: form.row.trim(),
        cost_price: Number(form.cost_price) || 0, sale_price: Number(form.sale_price) || 0,
        qty: Number(form.qty) || 1, status: 'available',
        item_id: form.item_id.trim(), note: form.note.trim(),
      });
      setModalOpen(false);
      await load(true);
    } catch (e) {
      Alert.alert('保存失败', String(e));
    } finally {
      setSaving(false);
    }
  };

  const remove = (t: OwnedTicket) => {
    Alert.alert('删除', `确定删除「${t.template_name} ${t.day} ${t.tier}」?`, [
      { text: '取消', style: 'cancel' },
      { text: '删除', style: 'destructive', onPress: async () => {
        try { await deleteOwnedTicket(t.id); await load(true); }
        catch (e) { Alert.alert('失败', String(e)); }
      } },
    ]);
  };

  const restock = async (t: OwnedTicket) => {
    try { await restockOwnedTicket(t.id, 1); await load(true); }
    catch (e) { Alert.alert('失败', String(e)); }
  };

  const renderItem = ({ item }: { item: OwnedTicket }) => (
    <Card style={styles.card}>
      <View style={styles.row}>
        <Text style={[styles.title, { color: c.text }]}>{item.template_name}</Text>
        <Badge label={item.status === 'sold' ? '已售完' : '在售'} variant={item.status === 'sold' ? 'gray' : 'success'} />
      </View>
      <Text style={[styles.sub, { color: c.textSecondary }]}>
        {[item.day, item.tier, item.section, item.row].filter(Boolean).join(' · ') || '未填票档'}
      </Text>
      <View style={styles.row}>
        <Text style={[styles.price, { color: c.primary }]}>售价 ¥{item.sale_price}</Text>
        <Text style={[styles.sub, { color: c.textSecondary }]}>拿货 ¥{item.cost_price} · 库存 {item.qty}</Text>
      </View>
      <View style={styles.actions}>
        <Pressable onPress={() => restock(item)} style={styles.action}>
          <PackagePlus size={16} color={c.primary} />
          <Text style={{ color: c.primary, fontSize: 12 }}>补货</Text>
        </Pressable>
        <Pressable onPress={() => remove(item)} style={styles.action}>
          <Trash2 size={16} color={c.error} />
          <Text style={{ color: c.error, fontSize: 12 }}>删除</Text>
        </Pressable>
      </View>
    </Card>
  );

  return (
    <SafeAreaView style={[styles.safe, { backgroundColor: c.background }]}>
      <View style={styles.header}>
        <View>
          <Text style={[styles.h1, { color: c.text }]}>自有票库存</Text>
          <Text style={[styles.sub, { color: c.textSecondary }]}>优先卖自己的票，卖出自动扣减</Text>
        </View>
        <Pressable onPress={openAdd} style={[styles.addBtn, { backgroundColor: c.primary }]}>
          <Plus size={18} color="#fff" />
        </Pressable>
      </View>

      {loading ? (
        <View style={styles.center}><ActivityIndicator color={c.primary} /></View>
      ) : tickets.length === 0 ? (
        <EmptyState title="还没有自有票" message="点右上角 + 添加" />
      ) : (
        <FlatList
          data={tickets}
          renderItem={renderItem}
          keyExtractor={(t) => String(t.id)}
          contentContainerStyle={styles.list}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); load(true); }} />}
        />
      )}

      <Modal visible={modalOpen} animationType="slide" onRequestClose={() => setModalOpen(false)}>
        <SafeAreaView style={[styles.safe, { backgroundColor: c.background }]}>
          <View style={styles.header}>
            <Text style={[styles.h1, { color: c.text }]}>添加自有票</Text>
            <Pressable onPress={() => setModalOpen(false)}><Text style={{ color: c.primary, fontSize: 15 }}>关闭</Text></Pressable>
          </View>
          <ScrollView contentContainerStyle={styles.form}>
            {([
              ['template_name', '模板/明星名 *', '如 容祖儿'],
              ['day', '日期', '如 20号'],
              ['tier', '票档', '如 980票面'],
              ['face_value', '票面值', ''],
              ['section', '区域', '如 内场 / 3区'],
              ['row', '排位', '如 3排'],
              ['cost_price', '拿货价', ''],
              ['sale_price', '对客售价 *', ''],
              ['qty', '库存张数', '1'],
              ['item_id', '关联商品ID', '卖出自动扣减用'],
              ['note', '备注', ''],
            ] as const).map(([key, label, ph]) => (
              <View key={key} style={styles.field}>
                <Text style={[styles.label, { color: c.textSecondary }]}>{label}</Text>
                <TextInput
                  value={form[key]}
                  onChangeText={(v) => setForm((f) => ({ ...f, [key]: v }))}
                  placeholder={ph}
                  keyboardType={['face_value', 'cost_price', 'sale_price', 'qty'].includes(key) ? 'numeric' : 'default'}
                  style={[styles.input, { color: c.text, borderColor: c.border, backgroundColor: c.surface }]}
                />
              </View>
            ))}
            <View style={styles.field}>
              <Text style={[styles.label, { color: c.textSecondary }]}>账号</Text>
              <ScrollView horizontal>
                {accounts.map((a) => (
                  <Pressable
                    key={a.id}
                    onPress={() => setForm((f) => ({ ...f, account_id: a.id }))}
                    style={[styles.chip, {
                      borderColor: form.account_id === a.id ? c.primary : c.border,
                      backgroundColor: form.account_id === a.id ? c.primary : 'transparent',
                    }]}
                  >
                    <Text style={{ color: form.account_id === a.id ? '#fff' : c.text, fontSize: 12 }}>
                      {a.remark || a.id}
                    </Text>
                  </Pressable>
                ))}
              </ScrollView>
            </View>
            <Pressable onPress={save} disabled={saving} style={[styles.saveBtn, { backgroundColor: c.primary }]}>
              <Text style={{ color: '#fff', fontSize: 15 }}>
                {saving ? '保存中...' : '保存'}
              </Text>
            </Pressable>
          </ScrollView>
        </SafeAreaView>
      </Modal>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1 },
  header: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', padding: spacing.md },
  h1: { ...typography.heading },
  sub: { ...typography.caption, marginTop: 2 },
  addBtn: { width: 36, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
  list: { padding: spacing.md, gap: 10 },
  card: { marginBottom: 0 },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  title: { ...typography.body, fontWeight: '600' },
  price: { ...typography.body, fontWeight: '600' },
  actions: { flexDirection: 'row', gap: 16, marginTop: 10 },
  action: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  form: { padding: spacing.md, gap: 12 },
  field: { gap: 4 },
  label: { ...typography.caption },
  input: { borderWidth: 1, borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 10, fontSize: 14 },
  chip: { borderWidth: 1, borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6, marginRight: 8 },
  saveBtn: { borderRadius: radius.md, paddingVertical: 14, alignItems: 'center', marginTop: 8 },
});

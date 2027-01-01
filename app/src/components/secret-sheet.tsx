import React, { useState } from 'react';
import { KeyboardAvoidingView, Modal, Platform, Pressable, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useT } from '../store';
import { errText } from '../i18n';
import { client } from '../ws';
import { useColors } from '../theme';
import { Icon, Spinner, Text, TextInput } from './ui';
import { Sheet, SheetBar } from './sheet';

/** Masked input sheet for sending a password or key directly to the computer's
 *  keychain (`secret.put`) without ever putting the raw value into drafts,
 *  the offline outbox or chat history. */
export function SecretSheet({ initialLabel = '', onClose, onSend }: {
  initialLabel?: string;
  onClose: () => void;
  onSend: (placeholder: string, label: string) => Promise<void>;
}) {
  const T = useT();
  const c = useColors();
  const insets = useSafeAreaInsets();
  const [label, setLabel] = useState(initialLabel);
  const [value, setValue] = useState('');
  const [plain, setPlain] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!value || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await client.call<{ service?: string; placeholder?: string }>('secret.put', { value });
      const placeholder = String(r?.placeholder ?? '');
      if (!placeholder) throw new Error(T('secretBoxFailed'));
      await onSend(placeholder, label);
      setValue('');
      onClose();
    } catch (e: any) {
      setError(errText(e?.code, e?.message || T('secretBoxFailed')));
      setBusy(false);
    }
  };

  return (
    <Modal visible transparent animationType="none" onRequestClose={onClose}>
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        <Sheet kind="fit" onClose={onClose}>
          <SheetBar title={T('secretTitle')} border />
          <View style={{ paddingHorizontal: 18, paddingTop: 14, paddingBottom: Math.max(insets.bottom, 16) + 8, gap: 12 }}>
            <View style={{ gap: 6 }}>
              <Text style={{ fontSize: 12.5, fontWeight: '500', color: c.text2 }}>{T('secretLabel')}</Text>
              <TextInput
                accessibilityLabel={T('secretLabel')}
                value={label}
                onChangeText={setLabel}
                placeholder={T('secretLabelPlaceholder')}
                placeholderTextColor={c.faint}
                autoCorrect={false}
                editable={!busy}
                style={{
                  fontSize: 15, paddingHorizontal: 12, paddingVertical: 10, borderRadius: 12,
                  backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, color: c.ink,
                }}
              />
            </View>
            <View style={{ gap: 6 }}>
              <Text style={{ fontSize: 12.5, fontWeight: '500', color: c.text2 }}>{T('secretValue')}</Text>
              <View style={{
                flexDirection: 'row', alignItems: 'center', borderRadius: 12,
                backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, paddingLeft: 12, paddingRight: 4,
              }}>
                <TextInput
                  accessibilityLabel={T('secretValue')}
                  value={value}
                  onChangeText={setValue}
                  placeholder={T('secretValuePlaceholder')}
                  placeholderTextColor={c.faint}
                  secureTextEntry={!plain}
                  autoFocus
                  autoCapitalize="none"
                  autoCorrect={false}
                  textContentType="none"
                  editable={!busy}
                  returnKeyType="send"
                  onSubmitEditing={() => void submit()}
                  style={{ flex: 1, fontSize: 15, paddingVertical: 10, color: c.ink }}
                />
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={plain ? T('secretHide') : T('secretShow')}
                  onPress={() => setPlain((p) => !p)}
                  hitSlop={8}
                  style={{ width: 38, height: 38, alignItems: 'center', justifyContent: 'center' }}
                >
                  <Icon name={plain ? 'visibility_off' : 'visibility'} size={20} color={c.muted} />
                </Pressable>
              </View>
              <Text style={{ fontSize: 12, lineHeight: 16, color: c.faint }}>{T('secretBoxHint')}</Text>
            </View>
            {!!error && <Text style={{ fontSize: 13, color: c.danger }}>{error}</Text>}
            <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 4 }}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={T('cancel')}
                onPress={onClose}
                disabled={busy}
                style={{
                  paddingHorizontal: 16, height: 40, borderRadius: 20, justifyContent: 'center',
                  borderWidth: 1, borderColor: c.lineStrong, opacity: busy ? 0.5 : 1,
                }}
              >
                <Text style={{ fontSize: 14, fontWeight: '500', color: c.text2 }}>{T('cancel')}</Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={T('send')}
                onPress={() => void submit()}
                disabled={!value || busy}
                style={{
                  paddingHorizontal: 18, height: 40, borderRadius: 20, justifyContent: 'center',
                  flexDirection: 'row', alignItems: 'center', gap: 6,
                  backgroundColor: c.ink, opacity: !value || busy ? 0.4 : 1,
                }}
              >
                {busy && <Spinner size={14} color={c.onInk} />}
                <Text style={{ fontSize: 14, fontWeight: '600', color: c.onInk }}>{T('send')}</Text>
              </Pressable>
            </View>
          </View>
        </Sheet>
      </KeyboardAvoidingView>
    </Modal>
  );
}

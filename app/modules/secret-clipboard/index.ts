import { requireNativeModule } from 'expo-modules-core';

/** No ordinary clipboard fallback: an older build must not promise expiration. */
export async function copySecret(value: string): Promise<void> {
  await requireNativeModule<{ copy(value: string): Promise<void> }>('SecretClipboard').copy(value);
}

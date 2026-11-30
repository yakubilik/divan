import React from 'react';
import { Redirect, useLocalSearchParams } from 'expo-router';
import { packLink, SCHEME } from '../src/pair';

/** `divan://link?v=2&fp=…&code=…`: a pairing code for the link door, opened as
 *  a link instead of scanned (docs/LINK.md). The pairing screen is where a
 *  code is judged and spent, so it is handed there whole, as it was written. */
export default function Link() {
  const params = useLocalSearchParams<Record<string, string | string[]>>();
  const q: string[] = [];
  for (const [key, value] of Object.entries(params)) {
    for (const one of Array.isArray(value) ? value : [value]) {
      q.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(one))}`);
    }
  }
  return <Redirect href={{ pathname: '/pair', params: { link: packLink(`${SCHEME}://link?${q.join('&')}`) } }} />;
}

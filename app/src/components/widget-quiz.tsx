import React, { useMemo, useState } from 'react';
import { Pressable, View } from 'react-native';
import * as Haptics from 'expo-haptics';
import { useColors } from '../theme';
import { useT } from '../store';
import { Icon, Segmented, Text } from './ui';
import { flashcards } from '../widgets';
import { CardButton, Frame, Muted, Title } from './widget-kit';

/** A quiz the person answers here, checked here, and the same questions as
 *  flashcards. Nothing goes back to the agent: the answers were in the call. */
export function QuizCard({ input }: { input: any }) {
  const T = useT();
  const cards = useMemo(() => flashcards(input), [input]);
  const hasQuiz = !!input.questions?.length;
  const [mode, setMode] = useState<'quiz' | 'cards'>(hasQuiz ? 'quiz' : 'cards');
  return (
    <Frame gap={12}>
      {!!input.title && <Title>{input.title}</Title>}
      {hasQuiz && (
        <Segmented options={['quiz', 'cards'] as const} value={mode} onChange={setMode}
          labels={{ quiz: T('wgQuiz'), cards: T('wgFlashcards') }} />
      )}
      {mode === 'quiz' ? <Quiz questions={input.questions} /> : <Cards cards={cards} />}
    </Frame>
  );
}

function Quiz({ questions }: { questions: { question: string; options: string[]; answer: number; explanation?: string }[] }) {
  const T = useT();
  const c = useColors();
  const [at, setAt] = useState(0);
  const [chosen, setChosen] = useState<(number | null)[]>(() => questions.map(() => null));
  const done = at >= questions.length;
  const score = chosen.filter((x, i) => x === questions[i].answer).length;
  if (done) {
    return (
      <View style={{ alignItems: 'center', gap: 10, paddingVertical: 12 }}>
        <Text style={{ fontSize: 34, fontWeight: '300' }}>{`${score}/${questions.length}`}</Text>
        <Muted>{T('wgScore', { n: score, total: questions.length })}</Muted>
        <CardButton title={T('wgAgain')} onPress={() => { setChosen(questions.map(() => null)); setAt(0); }} />
      </View>
    );
  }
  const q = questions[at];
  const pick = chosen[at];
  const answered = pick != null;
  const choose = (i: number) => {
    if (answered) return;
    setChosen((cur) => cur.map((x, k) => (k === at ? i : x)));
    void Haptics.notificationAsync(i === q.answer ? Haptics.NotificationFeedbackType.Success
                                                  : Haptics.NotificationFeedbackType.Error).catch(() => {});
  };
  return (
    <View style={{ gap: 10 }}>
      <Muted size={12}>{T('wgQuestionOf', { n: at + 1, total: questions.length })}</Muted>
      <Text style={{ fontSize: 16, fontWeight: '500', lineHeight: 22 }}>{q.question}</Text>
      {q.options.map((o, i) => {
        const right = answered && i === q.answer;
        const wrong = answered && i === pick && i !== q.answer;
        return (
          <Pressable key={i} onPress={() => choose(i)} disabled={answered} accessibilityRole="button" testID={`quiz-option-${i}`}
            style={{ flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, borderRadius: 10, borderWidth: 1,
                     borderColor: right ? c.ok : wrong ? c.danger : c.line,
                     backgroundColor: right ? c.okBg : wrong ? c.dangerBg : undefined }}>
            <Text style={{ flex: 1, fontSize: 15, color: right ? c.ok : wrong ? c.danger : c.ink }}>{o}</Text>
            {(right || wrong) && <Icon name={right ? 'check' : 'close'} size={16} color={right ? c.ok : c.danger} />}
          </Pressable>
        );
      })}
      {answered && !!q.explanation && <Muted>{q.explanation}</Muted>}
      <View style={{ flexDirection: 'row', justifyContent: 'flex-end' }}>
        <CardButton primary disabled={!answered} title={at === questions.length - 1 ? T('wgSeeScore') : T('wgNext')}
          onPress={() => setAt(at + 1)} />
      </View>
    </View>
  );
}

function Cards({ cards }: { cards: { front: string; back: string }[] }) {
  const T = useT();
  const c = useColors();
  const [at, setAt] = useState(0);
  const [back, setBack] = useState(false);
  const card = cards[at];
  const go = (to: number) => { setAt(to); setBack(false); };
  return (
    <View style={{ gap: 10 }}>
      <Pressable onPress={() => setBack(!back)} accessibilityRole="button" testID="flashcard"
        style={{ minHeight: 140, borderRadius: 12, padding: 18, alignItems: 'center', justifyContent: 'center', gap: 8,
                 backgroundColor: back ? c.fill : c.card, borderWidth: 1, borderColor: c.lineStrong }}>
        <Text style={{ fontSize: back ? 15 : 17, fontWeight: back ? '400' : '500', textAlign: 'center', lineHeight: 23 }}>
          {back ? card.back : card.front}
        </Text>
        {!back && <Muted size={12}>{T('wgTapToFlip')}</Muted>}
      </Pressable>
      <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <CardButton title={T('wgBack')} disabled={at === 0} onPress={() => go(at - 1)} />
        <Muted size={12}>{T('wgCardOf', { n: at + 1, total: cards.length })}</Muted>
        <CardButton primary title={T('wgNext')} disabled={at === cards.length - 1} onPress={() => go(at + 1)} />
      </View>
    </View>
  );
}

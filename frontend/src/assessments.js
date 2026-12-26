// The PHQ-9 (low mood) and GAD-7 (worry) questionnaires, with their official wording.
import { api } from './api.js';
import { showAlert } from './alerts.js';
import { buildAlert, possibleRisk } from './crisis.js';
import { store } from './store.js';
import { $, el, formatText, helplineItem, openModal, setHidden, toast } from './ui.js';

const STEM = 'Over the last 2 weeks, how often have you been bothered by any of the following problems?';
export const ANSWERS = ['Not at all', 'Several days', 'More than half the days', 'Nearly every day'];
const SELF_HARM_QUESTION = 8; // PHQ-9 question 9

export const QUESTIONNAIRES = {
  phq9: {
    name: 'PHQ-9',
    title: 'PHQ-9: questions about low mood',
    about: 'low mood',
    questions: [
      'Little interest or pleasure in doing things',
      'Feeling down, depressed, or hopeless',
      'Trouble falling or staying asleep, or sleeping too much',
      'Feeling tired or having little energy',
      'Poor appetite or overeating',
      'Feeling bad about yourself — or that you are a failure or have let yourself or your family down',
      'Trouble concentrating on things, such as reading the newspaper or watching television',
      'Moving or speaking so slowly that other people could have noticed? Or the opposite — being so fidgety or restless that you have been moving around a lot more than usual',
      'Thoughts that you would be better off dead or of hurting yourself in some way',
    ],
    // The highest score of each range, and its usual name. The server uses the same ones.
    ranges: [[4, 'Minimal'], [9, 'Mild'], [14, 'Moderate'], [19, 'Moderately severe'], [27, 'Severe']],
  },
  gad7: {
    name: 'GAD-7',
    title: 'GAD-7: questions about worry',
    about: 'anxiety',
    questions: [
      'Feeling nervous, anxious, or on edge',
      'Not being able to stop or control worrying',
      'Worrying too much about different things',
      'Trouble relaxing',
      "Being so restless that it's hard to sit still",
      'Becoming easily annoyed or irritable',
      'Feeling afraid, as if something awful might happen',
    ],
    ranges: [[4, 'Minimal'], [9, 'Mild'], [14, 'Moderate'], [21, 'Severe']],
  },
};

// Works out the result in the browser, with the same field names and labels as the server.
// answers: one number from 0 to 3 for each question. A missing answer is an error, never a 0.
export function scoreQuestionnaire(type, answers) {
  const { name, about, questions, ranges } = QUESTIONNAIRES[type];
  if (answers.length !== questions.length || !Array.from(answers).every((a) => [0, 1, 2, 3].includes(a))) {
    throw new RangeError(`${name} needs ${questions.length} answers from 0 to 3`);
  }
  const total = answers.reduce((sum, a) => sum + a, 0);
  const max = ranges.at(-1)[0];
  const label = ranges.find(([highest]) => total <= highest)[1];
  return {
    questionnaire: name,
    total_score: total,
    max_score: max,
    severity_label: label,
    interpretation: `You scored ${total} out of ${max}. On the ${name}, that is in the "${label.toLowerCase()}" range for signs of ${about} over the last two weeks. `
      + (total >= 10
        ? 'It could help to talk about this with a doctor or a counsellor.'
        : 'If things feel harder than this number suggests, trust that and talk to someone.'),
  };
}

// The help for an answer above 0 to the last PHQ-9 question, or null. It comes from the rules in the browser.
export function selfHarmAlert(type, answers) {
  return type === 'phq9' && answers[SELF_HARM_QUESTION] > 0 ? buildAlert(possibleRisk('QUESTIONNAIRE')) : null;
}

// ---------- The dialog ----------

let open = null; // the questionnaire in the dialog: { type, answers }

export function openQuestionnaire(type) {
  const { title, questions } = QUESTIONNAIRES[type];
  open = { type, answers: questions.map(() => null) };
  $('questionnaireTitle').textContent = title;
  $('questionnaireIntro').textContent = STEM;
  $('questionnaireForm').replaceChildren(...questions.map((question, i) => questionPart(open, question, i)));
  $('questionnaireResult').replaceChildren();
  showForm(true);
  showProgress();
  const mine = open;
  openModal('questionnaireModal', { onClose: () => { if (open === mine) close(); } });
}

// Nothing stays behind for the next person who uses this screen.
function close() {
  open = null;
  $('questionnaireForm').replaceChildren();
  $('questionnaireResult').replaceChildren();
}

function showForm(shown) {
  for (const id of ['questionnaireIntro', 'questionnaireForm', 'questionnaireProgress', 'questionnaireSubmit']) setHidden($(id), !shown);
  $('questionnaireSubmit').disabled = false;
  $('questionnaireMessage').textContent = '';
}

function showProgress() {
  const { answers } = open;
  $('questionnaireProgress').textContent = `${answers.filter((a) => a !== null).length} of ${answers.length} questions answered`;
}

function questionPart(mine, question, i) {
  const help = el('div', { role: 'alert' });
  const choices = ANSWERS.map((text, value) => {
    const radio = el('input', { type: 'radio', name: `question${i}`, value: String(value) });
    radio.addEventListener('change', () => {
      mine.answers[i] = value;
      showProgress();
      const alert = i === SELF_HARM_QUESTION ? selfHarmAlert(mine.type, mine.answers) : null;
      if (!alert) help.replaceChildren();
      else if (!help.hasChildNodes()) help.append(helpPart(alert));
    });
    return el('label', {}, radio, ` ${text}`);
  });
  return el('fieldset', { class: 'field' }, el('legend', {}, `${i + 1}. ${question}`), el('div', { class: 'row' }, ...choices), help);
}

// Shown inside the form as soon as the answer is chosen, without pulling the person out of the questions.
function helpPart(alert) {
  return el('div', { class: 'note note-bad stack' },
    el('strong', {}, alert.title), formatText(alert.message), ...alert.helplines.map(helplineItem));
}

async function submit(event) {
  event.preventDefault();
  if (!open) return;
  const mine = open;
  const { type, answers } = mine;
  const missing = answers.flatMap((a, i) => (a === null ? [i] : []));
  if (missing.length) {
    $('questionnaireMessage').textContent = `Please answer every question. Still open: ${missing.map((i) => i + 1).join(', ')}.`;
    $('questionnaireForm').querySelector(`input[name="question${missing[0]}"]`).focus();
    return;
  }

  const alert = selfHarmAlert(type, answers);
  let helpShown = Boolean(alert);
  if (alert) { // before anything is sent: it must not depend on a server or on consent
    $('questionnaireModal').querySelector('.modal-panel')?.focus(); // the button is about to go, so the focus could not return to it
    showAlert(alert);
  }

  let result = scoreQuestionnaire(type, answers);
  let notSaved = null;
  if (store.get('consent') !== true) {
    notSaved = 'This result was worked out in your browser and was not saved, because you have not agreed to MindCare storing your answers.';
  } else {
    $('questionnaireSubmit').disabled = true;
    $('questionnaireMessage').textContent = 'Working out your result…';
    try {
      const answer = await api.questionnaire(type, [...answers]);
      if (answer.alert && !helpShown) {
        showAlert(answer.alert);
        helpShown = true;
      }
      if (answer.saved === false || !Number.isInteger(answer.total_score)) notSaved = `This result was worked out in your browser and was not saved. ${answer.note ?? ''}`;
      else result = answer;
    } catch (error) {
      notSaved = `This result was worked out in your browser and was not saved. ${error.message}`;
    }
  }

  if (!notSaved) window.dispatchEvent(new CustomEvent('mindcare:questionnaire', { detail: { result } }));
  if (open === mine) showResult(result, notSaved, !helpShown);
  else toast(notSaved ? `Your ${result.questionnaire} answers were not saved.` : `Your ${result.questionnaire} result was saved.`, notSaved ? 'error' : 'success');
}

function showResult(result, notSaved, moveFocus) {
  showForm(false);
  const heading = el('h3', { tabindex: '-1' }, `${result.total_score} out of ${result.max_score}: ${result.severity_label}`);
  $('questionnaireResult').replaceChildren(el('div', { class: 'stack' },
    heading,
    el('p', {}, result.interpretation),
    el('p', {}, `The ${result.questionnaire} is a screening questionnaire, not a diagnosis. It gives a rough picture of the last two weeks. `
      + 'Only a doctor or therapist who talks with you can say what is behind it.'),
    el('p', { class: notSaved ? 'note note-warn' : 'muted small' }, notSaved ?? 'This result is saved. You can see the latest one next to the chat.')));
  if (moveFocus) heading.focus(); // otherwise the dialog with the helplines keeps it
}

export function initAssessments() {
  $('phq9Take').addEventListener('click', () => openQuestionnaire('phq9'));
  $('gad7Take').addEventListener('click', () => openQuestionnaire('gad7'));
  $('questionnaireForm').addEventListener('submit', submit);
}

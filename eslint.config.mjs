import firebaseRulesPlugin from '@firebase/eslint-plugin-security-rules';

export default [
  {
    ignores: ['dist/**/*', 'node_modules/**/*', 'modelflow_sdk/**/*'],
  },
  firebaseRulesPlugin.configs['flat/recommended'],
];

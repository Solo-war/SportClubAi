<template>
  <RouterView />
</template>

<style>
body {
  margin: 0;
  background: #f3f5ef;
  color: #17241d;
  font-family: system-ui, sans-serif;
  line-height: 1.5;
}

.cabinet {
  box-sizing: border-box;
  max-width: 46rem;
  margin: 0 auto;
  padding: clamp(1.5rem, 6vw, 4rem) 1.25rem;
}

.cabinet a {
  color: #184d38;
}

.cabinet h1 {
  line-height: 1.15;
}

.form-panel {
  display: grid;
  gap: 1rem;
  padding: clamp(1rem, 4vw, 2rem);
  border: 1px solid #d5dfd6;
  border-radius: 1rem;
  background: white;
}

.form-panel > label {
  display: grid;
  gap: 0.25rem;
}

.form-panel fieldset {
  min-width: 0;
  margin: 0;
  padding: 0.75rem;
  border: 1px solid #d5dfd6;
  border-radius: 0.5rem;
}

.form-panel fieldset label {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  margin: 0.25rem 0.75rem 0.25rem 0;
}

.cabinet input,
.cabinet select,
.cabinet button {
  font: inherit;
}

.cabinet input:not([type='checkbox'], [type='radio']),
.cabinet select,
.cabinet button {
  min-height: 2.75rem;
  box-sizing: border-box;
  padding: 0.4rem 0.75rem;
  border: 1px solid #667b6c;
  border-radius: 0.4rem;
}

.cabinet button {
  cursor: pointer;
  background: white;
  color: #184d38;
}

.cabinet button[type='submit'] {
  background: #1e6347;
  color: white;
}

.cabinet button:disabled {
  opacity: 0.65;
  cursor: wait;
}

.cabinet :focus-visible {
  outline: 2px solid #1e6347;
  outline-offset: 3px;
}

.form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
}
</style>

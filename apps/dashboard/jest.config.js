const nextJest = require('next/jest');

const createJestConfig = nextJest({
  dir: './',
});

const customJestConfig = {
  setupFilesAfterEnv: ['<rootDir>/jest.setup.js'],
  testEnvironment: 'jest-environment-jsdom',
  // Playwright specs live in tests/e2e and are run by `playwright test`, not Jest.
  testPathIgnorePatterns: ['<rootDir>/e2e/', '<rootDir>/tests/e2e/'],
  // Ignore Next.js standalone build output so package.json doesn't trigger Haste collisions.
  modulePathIgnorePatterns: ['<rootDir>/.next/'],
  coverageThreshold: {
    global: {
      branches: 40,
      functions: 50,
      lines: 50,
      statements: 50,
    },
  },
};

module.exports = createJestConfig(customJestConfig);

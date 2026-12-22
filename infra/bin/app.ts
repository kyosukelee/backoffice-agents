#!/usr/bin/env node
import { App } from 'aws-cdk-lib';
import { BackofficeStack } from '../lib/backoffice-stack';

const app = new App();
const ctx = (key: string, fallback: string): string => app.node.tryGetContext(key) ?? fallback;

new BackofficeStack(app, 'BackofficeAgents', {
  env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: ctx('region', 'ap-southeast-2') },
  creatorModelId: ctx('creatorModelId', 'au.anthropic.claude-haiku-4-5-20251001-v1:0'),
  reviewerModelId: ctx('reviewerModelId', 'au.anthropic.claude-sonnet-4-6'),
  description: 'Back-office AI agents: agents plan, the representative approves, the executor runs',
});

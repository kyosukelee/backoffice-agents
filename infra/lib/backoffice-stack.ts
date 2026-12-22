import * as path from 'path';
import { CfnOutput, Duration, Fn, RemovalPolicy, Stack, StackProps } from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as apigw from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpUserPoolAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as s3deploy from 'aws-cdk-lib/aws-s3-deployment';
import * as sfn from 'aws-cdk-lib/aws-stepfunctions';
import * as tasks from 'aws-cdk-lib/aws-stepfunctions-tasks';

export interface BackofficeStackProps extends StackProps {
  /** 作成エージェントが使うモデル(推論プロファイルまたはモデルのID) */
  readonly creatorModelId: string;
  /** 審査エージェントが使うモデル。作成とは別のモデルにする */
  readonly reviewerModelId: string;
}

/**
 * 画面（CloudFront） → API（Cognito のログインが必要） → 計画を作る → 一次確認 → 代表の承認を待つ → 実行係
 *
 * 「エージェントに実行させない」を、プロンプトではなく IAM で守る。
 * - 模擬会計(Ledger)に書けるのは実行係だけ
 * - 承認(Approvals)を書けるのは承認の Lambda だけ
 * - 作成と審査は、それぞれ自分のモデルしか呼べない
 * - 画面用の API(Web)は読むだけ。承認の受付は、承認の Lambda に直接つなぐ
 * - 監査ログ(Audit)は、どの Lambda も更新・削除できない
 */
export class BackofficeStack extends Stack {
  constructor(scope: Construct, id: string, props: BackofficeStackProps) {
    super(scope, id, props);
    if (props.creatorModelId === props.reviewerModelId) {
      throw new Error('作成と審査には別のモデルを指定してください(creatorModelId / reviewerModelId)');
    }

    // ---- 書類の置き場 ----
    const documents = new s3.Bucket(this, 'Documents', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });

    // ---- テーブル(使った分だけの課金。中身は架空のデータなので、スタックと一緒に消す) ----
    const table = (name: string, pk: string, sk?: string) =>
      new dynamodb.Table(this, name, {
        partitionKey: { name: pk, type: dynamodb.AttributeType.STRING },
        sortKey: sk ? { name: sk, type: dynamodb.AttributeType.STRING } : undefined,
        billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
        removalPolicy: RemovalPolicy.DESTROY,
      });
    const plans = table('Plans', 'run_id');
    const approvals = table('Approvals', 'run_id', 'plan_hash');
    const ledger = table('Ledger', 'kind', 'id');
    const audit = table('Audit', 'day', 'sk');

    // ---- Lambda(コードは共通、権限は役割ごとに別) ----
    const code = lambda.Code.fromAsset(path.join(__dirname, '../.build/lambda'));
    const fn = (name: string, handler: string, timeout: Duration, env: Record<string, string> = {}, module = 'handlers') => {
      const f = new lambda.Function(this, name, {
        runtime: lambda.Runtime.PYTHON_3_13,
        architecture: lambda.Architecture.ARM_64,
        handler: `backoffice.aws.${module}.${handler}`,
        code,
        memorySize: 1024,
        timeout,
        logGroup: new logs.LogGroup(this, `${name}Logs`, {
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: RemovalPolicy.DESTROY,
        }),
        environment: {
          PLANS_TABLE: plans.tableName,
          APPROVALS_TABLE: approvals.tableName,
          LEDGER_TABLE: ledger.tableName,
          AUDIT_TABLE: audit.tableName,
          DOCUMENTS_BUCKET: documents.bucketName,
          BEDROCK_REGION: this.region,
          ...env,
        },
      });
      f.addToRolePolicy(new iam.PolicyStatement({ actions: ['dynamodb:PutItem'], resources: [audit.tableArn] }));
      f.addToRolePolicy(
        new iam.PolicyStatement({
          effect: iam.Effect.DENY,
          actions: ['dynamodb:UpdateItem', 'dynamodb:DeleteItem', 'dynamodb:BatchWriteItem', 'dynamodb:PartiQLUpdate', 'dynamodb:PartiQLDelete'],
          resources: [audit.tableArn],
        }),
      );
      return f;
    };
    const planner = fn('Planner', 'plan_handler', Duration.minutes(15), { CREATOR_MODEL_ID: props.creatorModelId });
    const reviewer = fn('Reviewer', 'review_handler', Duration.minutes(15), { REVIEWER_MODEL_ID: props.reviewerModelId });
    const requester = fn('RequestApproval', 'request_approval_handler', Duration.seconds(30));
    const approver = fn('Approve', 'approve_handler', Duration.seconds(30));
    const executor = fn('Executor', 'execute_handler', Duration.minutes(2));

    const allow = (f: lambda.Function, resource: string, ...actions: string[]) =>
      f.addToRolePolicy(new iam.PolicyStatement({ actions: actions.map((a) => `dynamodb:${a}`), resources: [resource] }));
    allow(planner, plans.tableArn, 'PutItem');
    for (const f of [reviewer, requester, approver, executor]) allow(f, plans.tableArn, 'GetItem', 'UpdateItem');
    allow(approver, approvals.tableArn, 'PutItem');
    allow(executor, approvals.tableArn, 'GetItem');
    allow(executor, ledger.tableArn, 'PutItem');
    for (const f of [planner, reviewer, executor]) documents.grantRead(f);
    this.allowModel(planner, props.creatorModelId);
    this.allowModel(reviewer, props.reviewerModelId);

    // ---- 流れ ----
    const runId = sfn.JsonPath.stringAt('$$.Execution.Name');
    const plan = new tasks.LambdaInvoke(this, '計画を作る', {
      lambdaFunction: planner,
      payload: sfn.TaskInput.fromObject({ run_id: runId, processing_date: sfn.JsonPath.stringAt('$.processing_date') }),
      resultPath: sfn.JsonPath.DISCARD,
    });
    const review = new tasks.LambdaInvoke(this, '一次確認', {
      lambdaFunction: reviewer,
      payload: sfn.TaskInput.fromObject({ run_id: runId }),
      resultPath: sfn.JsonPath.DISCARD,
    });
    const wait = new tasks.LambdaInvoke(this, '代表の承認を待つ', {
      lambdaFunction: requester,
      integrationPattern: sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
      payload: sfn.TaskInput.fromObject({ run_id: runId, task_token: sfn.JsonPath.taskToken }),
      taskTimeout: sfn.Timeout.duration(Duration.days(7)),
      resultPath: '$.approval',
    });
    const execute = new tasks.LambdaInvoke(this, '実行係', {
      lambdaFunction: executor,
      payload: sfn.TaskInput.fromObject({ run_id: runId, plan_hash: sfn.JsonPath.stringAt('$.approval.plan_hash') }),
      resultPath: sfn.JsonPath.DISCARD,
      retryOnServiceExceptions: false, // 書き込みの途中かもしれないので、自動ではやり直さない
    });
    // 承認後に計画や元データが変わっていたら、計画から作り直して、もう一度代表に見せる
    execute.addCatch(plan, { errors: ['PlanTampered', 'SourceChanged'], resultPath: '$.refused' });

    const definition = plan
      .next(review)
      .next(wait)
      .next(
        new sfn.Choice(this, '代表の判断')
          .when(sfn.Condition.stringEquals('$.approval.decision', 'approve'), execute.next(new sfn.Succeed(this, '実行済み')))
          .otherwise(new sfn.Succeed(this, '差し戻し')),
      );
    const machine = new sfn.StateMachine(this, 'Flow', {
      definitionBody: sfn.DefinitionBody.fromChainable(definition),
      stateMachineType: sfn.StateMachineType.STANDARD,
      timeout: Duration.days(30),
    });
    machine.grantTaskResponse(approver);

    // ---- 画面用の API の Lambda。読むことと、計画を作り始めることだけができる ----
    const web = fn('Web', 'web_handler', Duration.seconds(20), {
      STATE_MACHINE_ARN: machine.stateMachineArn,
      PROCESSING_DATE: '2026-12-04', // サンプルの請求書に合わせた処理日
    }, 'api');
    allow(web, plans.tableArn, 'GetItem');
    allow(web, ledger.tableArn, 'Query');
    allow(web, audit.tableArn, 'Query');
    documents.grantRead(web, 'scenario1/invoices/*');
    machine.grantStartExecution(web);
    machine.grantRead(web);

    this.addWebApp(web, approver);

    new CfnOutput(this, 'StateMachineArn', { value: machine.stateMachineArn });
    new CfnOutput(this, 'ApproveFunction', { value: approver.functionName });
    new CfnOutput(this, 'DocumentsBucket', { value: documents.bucketName });
    new CfnOutput(this, 'PlansTable', { value: plans.tableName });
    new CfnOutput(this, 'ApprovalsTable', { value: approvals.tableName });
    new CfnOutput(this, 'LedgerTable', { value: ledger.tableName });
    new CfnOutput(this, 'AuditTable', { value: audit.tableName });
  }

  /** ログイン、API、画面の配信 */
  private addWebApp(web: lambda.Function, approver: lambda.Function) {
    // ---- ログイン。自分で登録はできず、管理者が作ったアカウントだけが使える ----
    const users = new cognito.UserPool(this, 'Users', {
      selfSignUpEnabled: false,
      signInAliases: { email: true },
      signInCaseSensitive: false,
      standardAttributes: { fullname: { required: true, mutable: true } },
      passwordPolicy: { minLength: 12, requireLowercase: true, requireUppercase: true, requireDigits: true, requireSymbols: false },
      accountRecovery: cognito.AccountRecovery.EMAIL_ONLY,
      userInvitation: {
        emailSubject: 'バックオフィスAIエージェントのログイン情報',
        emailBody: 'ログイン用のメールアドレス：{username}<br>仮のパスワード：{####}<br><br>最初のログインで、新しいパスワードを決めてください。',
      },
      removalPolicy: RemovalPolicy.DESTROY,
    });
    new cognito.CfnUserPoolGroup(this, 'Representative', {
      userPoolId: users.userPoolId, groupName: 'representative', description: '承認できる人（代表）',
    });
    // ログイン画面のアドレスは世界で重複できないので、スタックの番号の一部を付ける
    const unique = Fn.select(0, Fn.split('-', Fn.select(2, Fn.split('/', this.stackId))));
    users.addDomain('Login', {
      cognitoDomain: { domainPrefix: `backoffice-${unique}` },
      managedLoginVersion: cognito.ManagedLoginVersion.NEWER_MANAGED_LOGIN,
    });

    // ---- 画面と API を同じアドレスで配る ----
    const api = new apigw.HttpApi(this, 'Api', { createDefaultStage: false });
    new apigw.HttpStage(this, 'ApiStage', {
      httpApi: api, stageName: '$default', autoDeploy: true, throttle: { rateLimit: 10, burstLimit: 20 },
    });
    const site = new s3.Bucket(this, 'Site', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });
    const login = `https://backoffice-${unique}.auth.${this.region}.amazoncognito.com`;
    const distribution = new cloudfront.Distribution(this, 'Cdn', {
      defaultRootObject: 'index.html',
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(site),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        responseHeadersPolicy: new cloudfront.ResponseHeadersPolicy(this, 'Headers', {
          securityHeadersBehavior: {
            contentSecurityPolicy: {
              contentSecurityPolicy: `default-src 'self'; connect-src 'self' https://cognito-idp.${this.region}.amazonaws.com ${login}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'`,
              override: true,
            },
            contentTypeOptions: { override: true },
            frameOptions: { frameOption: cloudfront.HeadersFrameOption.DENY, override: true },
            referrerPolicy: { referrerPolicy: cloudfront.HeadersReferrerPolicy.NO_REFERRER, override: true },
            strictTransportSecurity: { accessControlMaxAge: Duration.days(365), override: true },
          },
        }),
      },
      additionalBehaviors: {
        '/api/*': {
          origin: new origins.HttpOrigin(`${api.apiId}.execute-api.${this.region}.amazonaws.com`),
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        },
      },
    });
    const appUrl = `https://${distribution.distributionDomainName}`;

    const client = users.addClient('WebClient', {
      generateSecret: false,
      preventUserExistenceErrors: true,
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
        callbackUrls: [`${appUrl}/`],
        logoutUrls: [`${appUrl}/`],
      },
      idTokenValidity: Duration.hours(1),
      accessTokenValidity: Duration.hours(1),
      refreshTokenValidity: Duration.hours(12),
    });
    new cognito.CfnManagedLoginBranding(this, 'LoginStyle', {
      userPoolId: users.userPoolId, clientId: client.userPoolClientId, useCognitoProvidedValues: true,
    });

    const authorizer = new HttpUserPoolAuthorizer('Login', users, { userPoolClients: [client] });
    const route = (method: apigw.HttpMethod, routePath: string, target: lambda.Function) =>
      api.addRoutes({
        path: routePath, methods: [method], authorizer,
        integration: new HttpLambdaIntegration(`${method}${routePath}`, target),
      });
    route(apigw.HttpMethod.GET, '/api/runs', web);
    route(apigw.HttpMethod.POST, '/api/runs', web);
    route(apigw.HttpMethod.GET, '/api/runs/{run_id}', web);
    route(apigw.HttpMethod.GET, '/api/runs/{run_id}/invoices/{key}', web);
    route(apigw.HttpMethod.GET, '/api/records', web);
    route(apigw.HttpMethod.POST, '/api/runs/{run_id}/decision', approver); // 承認だけは別の Lambda

    new s3deploy.BucketDeployment(this, 'DeploySite', {
      destinationBucket: site,
      sources: [
        s3deploy.Source.asset(path.join(__dirname, '../../frontend/dist')),
        s3deploy.Source.jsonData('config.json', {
          authority: `https://cognito-idp.${this.region}.amazonaws.com/${users.userPoolId}`,
          clientId: client.userPoolClientId,
          login,
        }),
      ],
      cacheControl: [s3deploy.CacheControl.fromString('public, max-age=0, must-revalidate')],
      distribution,
      distributionPaths: ['/*'],
    });

    new CfnOutput(this, 'AppUrl', { value: appUrl });
    new CfnOutput(this, 'UserPoolId', { value: users.userPoolId });
  }

  /** 指定したモデル(推論プロファイルと、その元のモデル)だけを呼べるようにする */
  private allowModel(f: lambda.Function, modelId: string) {
    const base = modelId.replace(/^(au|jp|apac|us|eu|global)\./, '');
    const resources = [`arn:aws:bedrock:*::foundation-model/${base}`];
    if (base !== modelId) resources.push(`arn:aws:bedrock:${this.region}:${this.account}:inference-profile/${modelId}`);
    f.addToRolePolicy(new iam.PolicyStatement({ actions: ['bedrock:InvokeModel'], resources }));
  }
}

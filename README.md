# Hands-on | Comparing synchronous and queued inference with Amazon Bedrock, Amazon SQS and AWS Lambda

[Português do Brasil · guia rápido](README.pt-BR.md)

## Meet the review API

A shopper who posts a product review wants to know the store received it. A team working through hundreds of reviews wants a summary. Do both people need to wait for the same result?

Our review API offers two paths. One keeps the request open while Nova Micro writes the summary. The other queues the review and returns a receipt so the client can look up the result later.

We’ll send the same review down both paths from CloudShell. Compare when the shopper can leave the page with when the team can read the summary.

**Time** 20–30 minutes including cleanup · **Region** us-east-1 · **Estimated cost** under US$1 for one short run

[CloudFormation template](lab.yaml) · [Python client](measure.py) · [Sample results](#5-compare-acceptance-and-completion-times) · [Cleanup](#7-clean-up-the-lab)

## Architecture

![AWS CloudShell sends signed requests through API Gateway to Lambda. The queued path uses SQS, Amazon Bedrock and DynamoDB, with a separate dead-letter queue for failed reviews.](images/architecture.png)

**Follow the numbers in the diagram.** The numbers identify the arrows, so you can skip the branches that don’t apply to your request. A synchronous request takes **1 → 2 → 3**. A queued review takes **1 → 2 → 4** before the customer gets a receipt. The worker then follows **3 → 6** on success or **5** after repeated failures. To retrieve a saved summary, follow **1 → 2 → 6**.

1. **Sign the request in CloudShell.** The Python client uses the current session’s temporary credentials to sign the HTTP request with AWS Signature Version 4 (SigV4). API Gateway checks the signature and the caller’s permission to invoke the route.
2. **Choose the path in Lambda.** API Gateway passes the method and resource path to one Python function. The handler uses them to distinguish a request for an immediate summary, a new job or a lookup by ID.
3. **Generate the summary in Amazon Bedrock.** Both paths call `Converse` with the same review, prompt and Nova Micro settings. On `POST /sync`, Lambda returns the summary directly to the caller. For a queued review, the worker takes the summary to step 6.
4. **Queue the review and return a receipt.** On `POST /jobs`, Lambda creates a `jobId` and sends it with the review to the **Inbox** queue. Once SQS accepts the message, the client receives HTTP 202. Follow the **Poll** arrow back to Lambda for the second half of the trip. The event source mapping reads one message per invocation and runs up to two invocations at a time. Each valid review now follows step 3.
5. **Isolate a failed review.** The test message marked `LAB_FAIL` triggers an exception before the model call. After each failed attempt, the message stays hidden until the 90-second visibility timeout expires. After three unsuccessful receives, SQS moves it to the **Failed** dead-letter queue on the next delivery attempt. The other reviews can finish in the meantime.
6. **Save and retrieve the summary.** The worker writes the summary and `DONE` to the **Jobs** table in DynamoDB. When the dashboard calls `GET /jobs/{jobId}`, Lambda reads that item by ID. If the lookup returns `NO_RESULT`, the table has no summary for that ID. The job may still be running, may have failed or may never have existed.

| Route | Lambda action | What the client receives |
| --- | --- | --- |
| `POST /sync` | Calls Bedrock Converse and waits for the model. | HTTP 200 with the complete summary. |
| `POST /jobs` | Sends the review and a new job ID to Amazon SQS. | HTTP 202 with the ID after SQS accepts the message. |
| `GET /jobs/{jobId}` | Reads the result by ID from DynamoDB. | HTTP 200 with `DONE` and the summary or `NO_RESULT` if the item is missing. |

CloudShell measures both waits from the moment it submits the queued review. The first timer stops when the store can thank the customer. The second stops when the support team can read the summary.

## Hands-on lab

### 1. Check model access and permissions

#### Explore the project

📂 **bedrock-review-queue-lab/**<br>
├─ 📄 [`lab.yaml`](lab.yaml) — defines both request paths<br>
└─ 📄 [`measure.py`](measure.py) — compares acceptance and completion

☁️ **What will we create on AWS?**

Deployment starts with `aws cloudformation deploy`. API Gateway and Lambda handle requests. SQS buffers work, a DLQ isolates failures and DynamoDB stores job status.

In the AWS console, select **US East (N. Virginia)**. Open **Amazon Bedrock → Models**, search for **Nova Micro**, select the model, and check **In-Region**. Look for the model ID **amazon.nova-micro-v1:0**. Confirm your account can invoke this model in the Region before deploying.

**Permissions.** Use a sandbox role authorized to use CloudShell, manage this CloudFormation stack and its REST API, Lambda function, event source mapping, queues, DynamoDB table, log group and IAM role, and pass the execution role to Lambda. The caller also needs `execute-api:Invoke` for the three methods, `cloudformation:DescribeStacks`, `sqs:GetQueueAttributes` on both queues, `sqs:SendMessage` on the source queue and `sqs:ReceiveMessage` on the dead-letter queue. Review the execution role in the template before acknowledging CAPABILITY_IAM.

**Estimated cost.** Budget less than US$1 for one comparison and one burst in us-east-1 with the supplied review and immediate cleanup. This estimate assumes a fresh stack and no previous messages. Repeated calls and retries can increase the cost.

| Component | Assumption for one run |
| --- | --- |
| [Amazon Bedrock](https://aws.amazon.com/bedrock/pricing/) | 21 short model calls if each valid review succeeds on the first attempt. |
| [API Gateway](https://aws.amazon.com/api-gateway/pricing/) and [Lambda](https://aws.amazon.com/lambda/pricing/) | 21 signed POST requests, status checks and worker invocations. |
| [SQS](https://aws.amazon.com/sqs/pricing/) and [DynamoDB](https://aws.amazon.com/dynamodb/pricing/on-demand/) | Two standard queues, 20 completed items and reads while the client polls. |

### 2. Deploy the Review API with AWS CloudFormation

Download [lab.yaml](lab.yaml) using the **Download raw file** button. Find the two POST routes in the template. The synchronous route calls the model directly. The queued route returns the job ID after `SendMessage` succeeds.

Open **CloudShell** in us-east-1. Choose **Actions → Upload file**, select **lab.yaml**, and wait for the upload confirmation. Keep the same terminal open until cleanup. The command below generates a unique stack name. If creation fails, inspect the stack events before continuing.

```bash
export AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
export STACK="review-lab-$(date +%s)"
aws cloudformation validate-template --template-body file://lab.yaml --query Capabilities
aws cloudformation deploy --stack-name "$STACK" --template-file lab.yaml --capabilities CAPABILITY_IAM
aws cloudformation wait stack-create-complete --stack-name "$STACK"
```

Go to **CloudFormation → Stacks**, filter by the stack name, and check for **CREATE_COMPLETE**. Open **Resources** and locate **Handler**, **Inbox**, **Failed** and **Jobs**. Your stack name will have an additional numeric suffix.

[![CloudFormation Resources shows the function, queues and event source mapping created for the lab.](images/resources.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/resources.png)

### 3. Verify the Integration Before Testing

Choose the physical ID of **Handler** to open Lambda. In **Function overview**, check that both API Gateway and SQS appear on the left.

[![Lambda shows API Gateway and SQS as triggers for the same function.](images/triggers.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/triggers.png)

Choose **Configuration → Triggers**, expand **Details** for the SQS trigger, and check **Batch size** and **Maximum concurrency**.

[![The enabled SQS trigger has a batch size of 1 and a maximum concurrency of 2.](images/mapping.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/mapping.png)

With a batch size of **1**, a failed review returns to the queue on its own. Maximum concurrency **2** allows this mapping to invoke up to two workers at a time. The limit applies to the SQS trigger. Requests to the synchronous endpoint can still invoke the function separately.

### 4. Measure Both Responses with Python

Download [measure.py](measure.py) and upload it through **CloudShell → Actions → Upload file**. The script reads the stack outputs and signs each request with the current session credentials. Use only the supplied sample data.

In the same CloudShell session, run the comparison once.

```bash
python3 measure.py compare --stack "$STACK"
```

The client submits a review about a pair of headphones to the synchronous endpoint first. It then submits the same review to the queued endpoint and uses the returned job ID to look up the summary. Repeat the command to see how the timings change after the first invocation.

[![CloudShell shows the synchronous summary, the queued job ID and the summary returned by the status route.](images/compare.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/compare.png)

### 5. Compare Acceptance and Completion Times

The synchronous timer stops when the client receives the summary. The acknowledgement timer stops when the client receives HTTP 202. The queued completion timer starts with the same POST and stops when the client observes `DONE`. It includes the time between status checks.

| Request | Time to first response | Time to observed summary | First response body |
| --- | ---: | ---: | --- |
| Synchronous | 993 ms | 993 ms | Review summary |
| Queued | 133 ms | 884 ms | Job ID |

**Look at the queued request.** The customer could leave the page **860 ms earlier**, and the client observed the summary **109 ms earlier** than on the synchronous call. The 133 ms receipt alone tells you nothing about when the summary was ready. These timings come from one CloudShell run. The model may finish between polls.

To see what happens when several reviews arrive close together, run the following command. It sends one deliberate failure directly to SQS, then submits 19 valid reviews through API Gateway in quick succession. Save the failure ID and keep `last-burst.json` until you finish the next check.

```bash
python3 measure.py burst --stack "$STACK"
```

[![CloudShell shows 19 accepted reviews, a 1.08-second submission window and 19 completed summaries.](images/completed.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/completed.png)

In this run, the client received acknowledgements in **57 ms** on average. It observed the completed summaries in **5,649 ms** on average. The client starts checking results after the last submission and reads the IDs in sequence. The measurements include that delay.

Open **Amazon SQS → Queues**, filter by your stack name, and refresh the list. Compare **Messages available** with **Messages in flight**.

[![The SQS console shows the source queue and the dead-letter queue filtered by stack name.](images/queues.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/queues.png)

At **3/19**, the source queue reported approximately zero visible messages. Sixteen summaries were still missing from the client’s results. A worker can hold a message while it processes it, and the client may have another poll to make. SQS counts are approximate.

Open **DynamoDB → Tables**, select the **Jobs** table for your stack, and choose **Explore table items → Scan → Run**. Look for the job ID from step 4. The application reads one item by key. The console scan lets you compare several summaries from the same run.

[![DynamoDB shows a completed job with its ID, status and summary.](images/jobs.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/jobs.png)

To find the failed review, run the following command from the same directory.

```bash
python3 measure.py dlq --stack "$STACK"
```

The worker raises an exception on `LAB_FAIL` before invoking Bedrock. The source queue hides the message for **90 seconds** after each receive. With **maxReceiveCount** set to **3**, allow about five minutes for redrive. Run the command again if the first check ends too soon.

[![CloudShell confirms the failed job ID in the dead-letter queue by matching it to the injected failure.](images/dlq.png)](https://raw.githubusercontent.com/higorbarbosa/bedrock-review-queue-lab/main/images/dlq.png)

**Compare the two job IDs.** The Failed queue held one message. The matching ID confirmed which review failed while all 19 valid reviews completed. The script reads messages without deleting them. A successful lookup in DynamoDB returns `DONE`. A missing item alone cannot tell you whether the job is waiting, failed or unknown.

### 6. Troubleshoot the Results

| Symptom | What to check |
| --- | --- |
| HTTP 403 from API Gateway | Verify the active identity has `execute-api:Invoke` on the deployed stage. Check the Region and use the signed client. |
| HTTP 502 or a failed invocation | Open the Lambda log group and check the model ID, regional access and invocation permissions. |
| No visible messages but results are missing | Check messages in flight, the SQS trigger state, the function logs and the job IDs in the DLQ. |
| No matching failure yet | Wait for redrive and rerun the DLQ command from the directory containing the latest `last-burst.json`. |
| Bedrock throttles calls with two workers | Check request and token quotas. The concurrency limit controls active workers, not tokens per minute. |

### 7. Clean Up the Lab

Check that the printed stack name matches the stack you created. Save your measurements first. CloudFormation removes the API, Lambda function, event source mapping, execution role, log group, both queues and the DynamoDB table.

```bash
echo "$STACK"
```

```bash
aws cloudformation delete-stack --stack-name "$STACK"
aws cloudformation wait stack-delete-complete --stack-name "$STACK" && echo STACK_REMOVED
```

Confirm **STACK_REMOVED** and verify that the stack is absent from the active stacks list. Remove `last-burst.json` and the two uploaded lab files from CloudShell if you no longer need them. If deletion fails, check CloudFormation Events for the resource that remains.

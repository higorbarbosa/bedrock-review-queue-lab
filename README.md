# Amazon Bedrock with SQS and Lambda: When is a review really done?

**Higor Barbosa · AWS Certified Generative AI Developer – Professional · AIP-C01 · Task 2.4 · Skill 2.4.1**

A customer posts a review about a pair of headphones. The store wants to thank them immediately. The support team wants a one-line summary on its dashboard. Which of those two things needs to wait for Amazon Bedrock?

In one run, the synchronous API returned the summary in **270 ms**. The queued API acknowledged the same review in **109 ms**. We saw the summary **676 ms** after submitting it. If you were building the dashboard, which of those numbers would you put on the screen?

[Run the lab](#1-deploy-from-aws-cloudshell) · [CloudFormation](lab.yaml) · [Python client](measure.py) · [Clean up](#6-delete-the-stack) · [Practice questions](#practice-questions)

Companion to [Architecting Amazon Bedrock Invocations: From Synchronous to Asynchronous at Enterprise Scale](https://builder.aws.com/content/3KJcNSa1362D1sPie9miSON4YrD/architecting-amazon-bedrock-invocations-from-synchronous-to-asynchronous-at-enterprise-scale). If you tried the [first-token lab](https://github.com/higorbarbosa/bedrock-first-token-lab), you measured when a reader could start reading. Here you will measure when a caller can leave and when the work is actually ready.

## Architecture: IAM-signed requests, bounded SQS consumption and result lookup

![AWS CloudShell calls API Gateway. Lambda invokes Bedrock directly or queues a review. A worker writes the summary to DynamoDB. Repeated failures move to the dead-letter queue.](images/architecture.png)

[Open the vector diagram](images/architecture.svg) · [View at full resolution](images/architecture.png)

1. **Sign the request.** CloudShell uses your temporary AWS credentials to sign the request with SigV4. No API key goes into the repository.
2. **Choose a route.** API Gateway checks IAM authorization and invokes one Lambda function. The function handles HTTP events and SQS records. Sharing code keeps the model and prompt identical.
3. **Wait for a summary.** On `POST /sync`, Lambda calls Amazon Nova Micro through Bedrock Converse. A successful HTTP 200 includes the summary.
4. **Accept a job.** On `POST /jobs`, Lambda creates a UUID, sends the review to a standard SQS queue and returns HTTP 202 with the ID. The Lambda event source mapping polls the queue. Each invocation gets one message, with up to two concurrent invocations from this mapping. Each worker still calls Converse synchronously. The queue makes the interaction asynchronous for the customer.
5. **Isolate failures.** A synthetic review triggers an exception before inference. After three unsuccessful receives, the SQS redrive policy moves the message to the dead-letter queue (DLQ) on a subsequent delivery opportunity.
6. **Check the result.** The worker saves the summary under its job ID in DynamoDB. `GET /jobs/{jobId}` performs a strongly consistent read. `NO_RESULT` means no summary exists yet. An unknown ID and a failed job also produce that response. The client checks the DLQ separately.

## Before you start

- [ ] Use an isolated AWS sandbox. Select **US East (N. Virginia)** in the console. The template targets **us-east-1**.
- [ ] Confirm that you can invoke **Amazon Nova Micro** (`amazon.nova-micro-v1:0`) in this Region. Check the model catalog and your account's inference permissions before deploying.
- [ ] Use a role allowed to create and delete this stack and its resources, including a Lambda execution role, pass that role, invoke the API with `execute-api:Invoke`, read CloudFormation outputs, get SQS attributes, send to the input queue and receive from the DLQ. Use synthetic reviews only. Anyone authorized to query this lab API can look up another job if they know its ID.
- [ ] Open [AWS CloudShell](https://us-east-1.console.aws.amazon.com/cloudshell/home?region=us-east-1). Use the standard environment with internet access, Git, AWS CLI v2, Python 3, boto3 and requests. You can do this from your browser.
- [ ] Allow about 15–25 minutes, including cleanup. Budget **under US$1** for one short run with the supplied inputs and immediate deletion. This is an estimate. Model tokens, API requests, queues, logs, database operations and Lambda execution can incur charges. Check [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) and your account quotas.

## 1. Deploy from AWS CloudShell

Open the terminal icon in the AWS console. If a welcome dialog appears, choose **Close**. Check that the name `review-lab` is unused in CloudFormation. A deploy against an existing name could update another stack.

```bash
export AWS_REGION=us-east-1
export AWS_DEFAULT_REGION=us-east-1
git clone https://github.com/higorbarbosa/bedrock-review-queue-lab.git
cd bedrock-review-queue-lab
python3 -c 'import boto3, requests'
aws cloudformation deploy --template-file lab.yaml --stack-name review-lab --capabilities CAPABILITY_IAM --region us-east-1
```

If the imports fail, run `python3 -m pip install --user boto3 requests`. The template uses the AWS SAM transform with inline code. You can deploy it directly through CloudFormation. **CAPABILITY_IAM** acknowledges creation of an execution role. Open [lab.yaml](lab.yaml) and check the model ARN and the permissions on the two data stores before continuing.

In **CloudFormation → Stacks → review-lab → Resources**, wait for **CREATE_COMPLETE**. Find the physical names for **Handler**, **Inbox**, **Failed** and **Jobs**. CloudFormation adds a suffix, so yours will differ.

![CloudFormation resources in the review-lab stack](images/resources.jpg)

*The stack creates the REST API, the queues and the event source mapping. Failed is the logical name of a queue. Its green CREATE_COMPLETE status means creation succeeded.*

Open **Lambda → Functions → review-lab-Handler-…**. Look at the two sources on the left.

![API Gateway and SQS triggers on the same function](images/triggers.jpg)

*The three routes share a function with the SQS consumer. A synchronous request can still compete with queued work for account capacity.*

Choose **Configuration → Triggers → SQS → Details**. Check these settings against the template.

![Lambda SQS trigger details](images/mapping.jpg)

*Batch size 1 isolates the failing record. Maximum concurrency 2 controls invocations from this queue.*

| Field | Lab setting | What changes if you adjust it? |
|---|---|---|
| Batch size | 1 | With larger batches, an exception can cause successful neighbors to be retried unless you report partial batch failures. |
| Maximum concurrency | 2 | Removing this setting allows the mapping to scale higher. Two workers can still exceed a token or request budget. |
| Function timeout | 15 seconds | A slow invocation can time out. The client may still have enough time to receive an acknowledgement on the queued route. |
| Visibility timeout | 90 seconds | A failed receive hides the message temporarily. Setting it too low risks overlapping deliveries. A longer value delays the next attempt. |
| Maximum receives | 3 | Increasing it gives transient issues more chances and makes the failure experiment take longer. |

## 2. Measure two different waits

In the same CloudShell directory, run:

```bash
python3 measure.py compare
```

The client reads the endpoint from the stack outputs and signs each request. It submits the same fictional headphone review twice. Read the **status code** before comparing the milliseconds.

![CloudShell shows synchronous output, acknowledgement, job ID and the observed result](images/compare.jpg)

*The first call returns a sentence. The second returns a tracking ID. The GET request is where the client finally sees the queued summary.*

| One run in us-east-1 | Elapsed from the start of that request | What the customer had |
|---|---:|---|
| POST /sync | 270 ms | A complete summary |
| POST /jobs | 109 ms | An accepted job ID |
| First observed DONE for that job | 676 ms | A complete summary, including time spent waiting and polling |

The customer got a receipt **161 ms earlier**. The dashboard saw the result **406 ms later**. Repeat the test and compare. Function initialization, queue polling, network trips and model latency vary. The synchronous call always goes first here, so a cold start can affect the comparison. These are observations from one pair of calls, not a service guarantee.

## 3. Submit 20 messages and follow the backlog

A store is running a promotion. Nineteen customers submit reviews while one malformed test record keeps failing. Can the dashboard show the valid summaries before operations resolves the bad record?

```bash
python3 measure.py burst
```

The client injects one message directly into **Inbox** with the marker `LAB_FAIL`. Then it sends 19 valid reviews through the API in quick succession, each with a new job ID. This separates the failure exercise from client-side HTTP errors. Save the printed failure ID. Keep `last-burst.json` in this directory until the next step.

![CloudShell showing acceptance and progressive completion of valid reviews](images/completed.jpg)

*The 19 POSTs took 1.15 seconds to submit. Their mean acknowledgement was 60 ms and the mean time to observe a completed summary was 5,732 ms.*

Look at **11/19**. SQS already reported approximately zero visible messages. Eight results were still unobserved. Some messages can be in flight, the counters are approximate and the client checks each ID in turn. The next poll caught all 19. Polling adds delay, so the measured time includes more than inference.

Open **Amazon SQS → Queues**, filter by `review-lab` and refresh. **Messages available** counts visible messages approximately. **Messages in flight** includes received messages hidden by the visibility timeout. Avoid polling the source queue manually because it changes the receive count.

![Filtered SQS console with the source and dead-letter queues](images/queues.jpg)

*Inbox feeds Lambda. Failed holds exhausted messages. The screenshot includes earlier diagnostic runs, so check the job ID rather than assuming that a count belongs to your batch.*

## 4. Prove which message failed

```bash
python3 measure.py dlq
```

Leave the terminal open. Three 90-second visibility windows can take about four and a half minutes plus polling and backoff. The script reads the DLQ and compares the body to the saved UUID. It temporarily hides received messages for five seconds and leaves them in the queue. Run this only against the lab queues.

![CloudShell matching the failed job ID to the message in the DLQ](images/dlq.jpg)

*Compare the identifier printed before submission with the one after redrive. A matching ID isolates the test failure even if the queue contains older messages.*

## 5. Inspect a completed summary

Open **DynamoDB → Tables → review-lab-Jobs-… → Explore table items**. Choose **Scan** and **Run** for this small sandbox. Find a completed job and read its summary. The application itself uses a key lookup. A scan here is just a way to browse a few results.

![DynamoDB results showing jobId, status and summary](images/jobs.jpg)

*The table contains successful jobs from several runs. The synchronous route returns its answer directly. The failing record raises an exception before calling Bedrock.*

A standard queue can deliver the same message again. The handler looks for an existing result and uses a conditional write to protect the first stored summary. If the function fails after inference but before writing, another delivery may pay for inference again. A client repeating a POST also gets a fresh ID. For production, use a caller-supplied idempotency key, per-tenant access checks and explicit failure status with expiration.

## 6. Delete the stack

Run this even if a test stopped early. Deleting the stack removes the lab table, queues, API, function, execution role and managed log group. Save any results you need first.

```bash
aws cloudformation delete-stack --stack-name review-lab --region us-east-1
aws cloudformation wait stack-delete-complete --stack-name review-lab --region us-east-1 && echo 'Stack deleted'
rm -f last-burst.json
```

In CloudFormation, filter by **Deleted** and check **DELETE_COMPLETE**. If deletion fails, open **Events** and resolve the specific dependency before retrying.

## Troubleshooting

- **403 before you get a job ID:** Check the caller's API invocation permission, current CloudShell credentials, Region and stage. The queue can only buffer submissions that reach it. We encountered 403s during a concurrent submission test and used sequential signed requests for the recorded run. A partially accepted run can leave extra jobs in the stack.
- **500 or 502 on /sync:** Open the function's CloudWatch logs. Check model availability, Bedrock permissions and throttling before sending more requests. An inference error in the worker can send valid reviews to the DLQ too.
- **A result is missing:** Compare the IDs in the DLQ with the saved file. Check the SQS trigger and CloudWatch logs. Rerun the DLQ command after redrive if needed. A single DLQ count does not identify a job.
- **Repeated load tests:** Each burst overwrites the local ID file. Finish the DLQ check first. Use a new sandbox stack for independent measurements.

## How to interpret the experiment

The queue is useful when callers can leave and a slower worker can catch up. If new jobs keep arriving faster than workers can drain them, increase capacity within model quotas or slow admissions. Watch the age of the oldest message alongside accepted jobs, finished jobs and failures. A fast acknowledgement alone can hide a growing backlog.

**One detail for the exam:** This is application-level asynchronous processing. A worker calls Converse for each review. You do not need native asynchronous model invocation to implement this pattern.

## Practice questions

**1. A shopper can leave immediately, but the support dashboard needs a summary later. Which response should the application return?**

<details><summary>Answer</summary>

Return 202 with a job ID after SendMessage succeeds. Give the dashboard a status endpoint. Returning 200 with the actual summary would require waiting for inference.
</details>

**2. The queue reports zero visible messages. Can you tell the manager all summaries are ready?**

<details><summary>Answer</summary>

Check completion by job ID. Received messages can be invisible while the worker processes them, and queue metrics are approximate.
</details>

**3. Two Lambda workers still receive Bedrock throttling errors. Why?**

<details><summary>Answer</summary>

Concurrency limits active invocations. Short calls can still exceed requests per minute, and longer prompts can exceed tokens per minute. Add quota-aware admission and bounded retries with backoff and jitter.
</details>

**4. Which DLQ receives a repeatedly failing SQS record?**

<details><summary>Answer</summary>

Configure redrive on the source queue. The event source mapping polls SQS and invokes the function synchronously. Lambda's asynchronous invocation DLQ applies to a different delivery mechanism.
</details>

**5. Would streaming solve the same problem for an interactive chat?**

<details><summary>Answer</summary>

Streaming lets the reader see partial output while the connection remains open. A queued job lets the client disconnect and retrieve a result later. Choose based on when the customer needs the first useful output.
</details>

## Takeaway

The store can thank the customer once SQS accepts the review. The support dashboard needs a separate signal: a stored summary for the same job ID. Track acceptance latency and completion latency independently, and make sure a failed job has an owner.

Further reading: [Lambda and SQS scaling](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html) · [SQS dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html) · [Bedrock Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html)

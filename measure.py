"""Run in us-east-1 from AWS CloudShell with the lab stack deployed."""
import argparse
import json
import time
import uuid
from pathlib import Path

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

parser = argparse.ArgumentParser()
parser.add_argument('test', choices=['compare', 'burst', 'dlq'])
parser.add_argument('--stack', default='review-lab')
args = parser.parse_args()
region = 'us-east-1'
session = boto3.Session(region_name=region)
stack = session.client('cloudformation').describe_stacks(StackName=args.stack)['Stacks'][0]
cfg = {o['OutputKey']: o['OutputValue'] for o in stack['Outputs']}
creds = session.get_credentials().get_frozen_credentials()
sqs = session.client('sqs')
review = 'The headphones sound great, but the left ear pad came loose after two days.'
clock = time.perf_counter


def call(path, value=None):
    url = cfg['Endpoint'] + path
    body = json.dumps({'review': value}).encode() if value else None
    method = 'POST' if body else 'GET'
    req = AWSRequest(method=method, url=url, data=body,
                     headers={'Content-Type': 'application/json'})
    SigV4Auth(creds, 'execute-api', region).add_auth(req)
    response = requests.request(method, url, data=body, headers=dict(req.headers), timeout=32)
    response.raise_for_status()
    expected = 202 if path == '/jobs' else 200
    if response.status_code != expected:
        raise RuntimeError(response.status_code)
    return response.json()


def send():
    start = clock()
    result = call('/jobs', review)
    return result['jobId'], start, clock() - start


def depth(key):
    return int(sqs.get_queue_attributes(
        QueueUrl=cfg[key], AttributeNames=['ApproximateNumberOfMessages']
    )['Attributes']['ApproximateNumberOfMessages'])


def run():
    compare = args.test == 'compare'
    if compare:
        start = clock()
        answer = call('/sync', review)
        print(f"POST /sync    200   {(clock()-start)*1000:.0f} ms   {answer['summary']}")
    count = 1 if compare else 19
    if not compare:
        failure = str(uuid.uuid4())
        sqs.send_message(QueueUrl=cfg['QueueUrl'], MessageBody=json.dumps(
            {'jobId': failure, 'review': 'LAB_FAIL'}))
        print('Injected failure via SQS:', failure, flush=True)
        Path('last-burst.json').write_text(json.dumps([failure]))
    jobs = [send() for _ in range(count)]
    pending = {key: start for key, start, _ in jobs}
    print(f"POST /jobs    202   {count} accepted   mean ACK {sum(x[2] for x in jobs)*1000/count:.0f} ms")
    if compare:
        print('jobId:', jobs[0][0])
    else:
        Path('last-burst.json').write_text(json.dumps([failure] + list(pending)))
        print(f'POST window: {clock()-jobs[0][1]:.2f} s')
    deadline = clock() + (60 if compare else 180)
    previous = None
    times = []
    while clock() < deadline:
        keys = list(pending)
        for key, result in zip(keys, map(lambda k: call('/jobs/'+k), keys)):
            if result['status'] == 'DONE':
                times.append(clock()-pending.pop(key))
                if compare:
                    print('GET /jobs/{jobId}   DONE  ', result['summary'])
        state = (len(times), depth('QueueUrl'), depth('DeadLetterUrl'))
        if state != previous:
            print(f"Completed {state[0]}/{count}   visible ~{state[1]}   DLQ ~{state[2]}", flush=True)
            previous = state
        if not pending:
            print(f"Mean time to observed result: {1000*sum(times)/len(times):.0f} ms ({len(times)} results)")
            return
        time.sleep(0.4 if compare else 3 if len(pending)>1 else 10)
    raise SystemExit('Timed out. Check the function logs and inspect the DLQ.')


if args.test == 'dlq':
    target = json.loads(Path('last-burst.json').read_text())[0]
    for _ in range(42):
        messages = sqs.receive_message(QueueUrl=cfg['DeadLetterUrl'], WaitTimeSeconds=3,
                                       VisibilityTimeout=5, MaxNumberOfMessages=10).get('Messages', [])
        for msg in messages:
            job = json.loads(msg['Body'])
            if job['jobId'] == target and job['review'] == 'LAB_FAIL':
                print('Confirmed in DLQ:', job)
                break
        else:
            time.sleep(5)
            continue
        break
    else:
        raise SystemExit('No matching failure yet. Try again after redrive.')
else:
    run()

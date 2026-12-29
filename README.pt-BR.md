# Hands-on | Comparando inferência síncrona e processamento com SQS

[English · guia completo com capturas](README.md)

Uma API pode aceitar uma avaliação antes de terminar a análise. Vamos comparar o tempo de aceite com o tempo até o resultado e observar o que acontece quando o processamento falha.

## Conhecendo a estrutura do projeto

📂 **bedrock-review-queue-lab/**<br>
├─ 📄 [lab.yaml](lab.yaml) — define os dois fluxos<br>
└─ 📄 [measure.py](measure.py) — compara aceite e conclusão

☁️ Criação na AWS · aws cloudformation deploy — API Gateway e Lambda recebem as chamadas. O SQS absorve picos, uma DLQ isola falhas e o DynamoDB registra o estado de cada tarefa.

## 1. Prepare o CloudShell

Use uma conta de testes em us-east-1 com acesso ao Nova Micro e permissões para criar a stack, passar funções IAM e invocar a API. A execução pode gerar custos. Baixe os dois arquivos acima com **Download raw file**. No CloudShell, escolha **Actions → Upload file** para cada um. Confira os nomes e valide o template.

```bash
ls -l lab.yaml measure.py
export AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
export STACK="review-lab-$(date +%s)"
aws cloudformation validate-template --template-body file://lab.yaml --query Capabilities
```

## 2. Crie os recursos

Revise as permissões em lab.yaml antes de aceitar CAPABILITY_IAM. Mantenha o mesmo terminal para preservar STACK.

```bash
aws cloudformation deploy --stack-name "$STACK" --template-file lab.yaml --capabilities CAPABILITY_IAM
aws cloudformation wait stack-create-complete --stack-name "$STACK"
```

## 3. Compare os resultados

Primeiro compare as duas rotas. Em seguida observe a fila sob carga e, por fim, teste o envio à fila de mensagens não processadas. HTTP 202 confirma apenas o aceite.

```bash
python3 measure.py compare --stack "$STACK"
python3 measure.py burst --stack "$STACK"
python3 measure.py dlq --stack "$STACK"
```

## 4. Limpeza

Exclua apenas a stack criada neste terminal. Confirme a remoção no CloudFormation.

```bash
aws cloudformation delete-stack --stack-name "$STACK"
aws cloudformation wait stack-delete-complete --stack-name "$STACK" && echo STACK_REMOVED
```

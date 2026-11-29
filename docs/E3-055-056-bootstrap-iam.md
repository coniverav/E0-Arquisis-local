# IAM para bootstrap y despliegue de sagas

Esta guía prepara el bootstrap CDK y el despliegue exclusivo de
`EnergySharkProd-Sagas` en la cuenta `521294961974`, región `us-east-2`. No
autoriza desplegar `ExistingInfrastructure`, `Monitoring` ni modificar E2.

## Documentos

Los documentos versionados en `infra/cdk/iam/` son políticas administradas por
el cliente, no roles ni credenciales:

| Política | Uso |
| --- | --- |
| `EnergySharkCdkBootstrapOperator-us-east-2` | Permiso temporal de `grupo10` para crear solamente `CDKToolkit`. |
| `EnergySharkSagasCfnExecution-us-east-2` | Permisos de CloudFormation para los recursos de `EnergySharkProd-Sagas`. |
| `EnergySharkCdkBootstrapBoundary-us-east-2` | Límite máximo de todos los roles del bootstrap. |
| `EnergySharkCdkDeployCaller-us-east-2` | Permiso permanente de `grupo10` para asumir los tres roles de publicación/despliegue. |

Ninguna política contiene `AdministratorAccess`. El rol de lookup queda fuera:
todo comando operativo debe usar `--no-lookups`.

## Preparación en la consola

Esta operación requiere temporalmente un administrador IAM distinto del
despliegue normal.

1. En **IAM > Policies > Create policy > JSON**, crear primero la boundary y
   luego las políticas de ejecución, bootstrap y caller usando exactamente los
   nombres y archivos anteriores.
2. Adjuntar temporalmente `EnergySharkCdkBootstrapOperator-us-east-2` al
   usuario `grupo10`. No adjuntar `AdministratorAccess`.
3. No crear manualmente los roles `cdk-hnb659fds-*`: los crea `CDKToolkit`.
4. Finalizado el bootstrap, retirar la política temporal y adjuntar solamente
   `EnergySharkCdkDeployCaller-us-east-2` a `grupo10`.

Antes de aplicar una política, IAM Access Analyzer debe validarla como política
de identidad:

```bash
cd "$HOME/Proyecto Arquisis/E0-Arquisis-local"
for policy in infra/cdk/iam/*.json; do
  aws accessanalyzer validate-policy \
    --region us-east-2 \
    --policy-type IDENTITY_POLICY \
    --policy-document "file://$policy"
done
```

La salida debe carecer de errores. Esta validación consulta AWS, por lo que no
forma parte de las pruebas offline del repositorio.

## Bootstrap desde WSL

Verificar primero la sesión MFA y detenerse si la cuenta no coincide:

```bash
aws sts get-caller-identity
aws configure get region
```

Luego ejecutar una sola vez:

```bash
cd "$HOME/Proyecto Arquisis/E0-Arquisis-local/infra/cdk"
export AWS_ACCOUNT_ID=521294961974
export AWS_REGION=us-east-2
export AWS_DEFAULT_REGION=us-east-2
export CDK_DEFAULT_ACCOUNT="$AWS_ACCOUNT_ID"
export CDK_DEFAULT_REGION="$AWS_REGION"

.venv/cli/node_modules/.bin/cdk bootstrap \
  "aws://${AWS_ACCOUNT_ID}/${AWS_REGION}" \
  --cloudformation-execution-policies \
  "arn:aws:iam::${AWS_ACCOUNT_ID}:policy/EnergySharkSagasCfnExecution-us-east-2" \
  --custom-permissions-boundary EnergySharkCdkBootstrapBoundary-us-east-2 \
  --apply-permissions-boundary-to-all-roles \
  --no-bootstrap-customer-key \
  --termination-protection
```

No usar `--trust`: el bootstrap queda en la misma cuenta. La clave administrada
por AWS evita crear una KMS key; cambiar esa opción requiere ampliar S3/KMS.

## Verificación posterior al bootstrap

Comprobar `CDKToolkit`, la versión y cada rol antes de retirar el permiso
temporal:

```bash
aws cloudformation describe-stacks \
  --region us-east-2 --stack-name CDKToolkit
aws ssm get-parameter --region us-east-2 \
  --name /cdk-bootstrap/hnb659fds/version

for role in deploy file-publishing image-publishing lookup cfn-exec; do
  aws iam get-role \
    --role-name "cdk-hnb659fds-${role}-role-521294961974-us-east-2" \
    --query 'Role.[RoleName,PermissionsBoundary.PermissionsBoundaryArn]'
done

aws iam list-attached-role-policies \
  --role-name cdk-hnb659fds-cfn-exec-role-521294961974-us-east-2
```

Los cinco roles deben mostrar la boundary y el rol `cfn-exec` debe tener
`EnergySharkSagasCfnExecution-us-east-2`, nunca `AdministratorAccess`.
Esa política permite `ssm:GetParameters` únicamente sobre
`/cdk-bootstrap/hnb659fds/version`, que CloudFormation consulta al preparar el
change set para validar la versión del bootstrap.

## Simulación de permisos

IAM Policy Simulator no sustituye un change set, pero permite verificar casos
positivos y negativos. Ejemplo para la política de ejecución más su boundary:

```bash
cd "$HOME/Proyecto Arquisis/E0-Arquisis-local"
aws iam simulate-custom-policy \
  --policy-input-list file://infra/cdk/iam/EnergySharkSagasCfnExecution-us-east-2.json \
  --permissions-boundary-policy-input-list file://infra/cdk/iam/EnergySharkCdkBootstrapBoundary-us-east-2.json \
  --action-names lambda:CreateFunction \
  --resource-arns arn:aws:lambda:us-east-2:521294961974:function:EnergySharkProd-Sagas-Test \
  --context-entries \
    ContextKeyName=aws:RequestTag/Project,ContextKeyValues=EnergyShark,ContextKeyType=string \
    ContextKeyName=aws:RequestTag/Environment,ContextKeyValues=prod,ContextKeyType=string \
    ContextKeyName=aws:RequestTag/ManagedBy,ContextKeyValues=AWS-CDK,ContextKeyType=string
```

Casos mínimos para registrar antes del despliegue:

| Caso | Resultado esperado |
| --- | --- |
| `sts:AssumeRole` a deploy/file/image publisher con la política caller | `allowed` |
| `sts:AssumeRole` al lookup role o a un rol ajeno | `implicitDeny` |
| Crear Lambda `EnergySharkProd-Sagas-*` con las tres etiquetas | `allowed` |
| Crear Lambda con otro prefijo o sin etiquetas | `implicitDeny` |
| `iam:PassRole` de un rol del stack a Lambda/Step Functions/EC2 | `allowed` |
| Mismo `PassRole` a ECS o sobre un rol ajeno | `implicitDeny` |
| Crear/actualizar `EnergySharkProd-Sagas` | permitido por la boundary |
| Modificar `ExistingInfrastructure` o `Monitoring` | `implicitDeny` |
| Eliminar `EnergySharkProd-Sagas` para recuperar `ROLLBACK_COMPLETE` | `allowed` |
| Eliminar otro stack | `implicitDeny` |
| Crear un security group en la VPC productiva y etiquetarlo | `allowed` |
| Etiquetar el SG en llamadas separadas de CloudFormation | `allowed` solo para tags del proyecto o reservados `aws:*` |
| Revocar el egress o borrar un SG fallido antes de etiquetarlo | `allowed` solo vía servicio AWS y en la VPC productiva |
| Mutar un SG etiquetado por otro stack | `implicitDeny` |
| Crear el security group en otra VPC/región | `implicitDeny` |

Para `iam:PassRole` se debe incluir el contexto
`iam:PassedToService=lambda.amazonaws.com` (o el servicio correspondiente). El
simulador puede requerir contexto adicional y no modela todos los controles del
servicio; revisar siempre el change set real.

## Synth, diff y despliegue futuro

La validación local no consulta AWS:

```bash
cd "$HOME/Proyecto Arquisis/E0-Arquisis-local/infra/cdk"
AWS_EC2_METADATA_DISABLED=true JSII_RUNTIME_PACKAGE_CACHE_ROOT=/tmp/jsii-cache \
  .venv/cli/node_modules/.bin/cdk synth EnergySharkProd-Sagas \
  -c environment=prod -c deploymentScope=sagas \
  --exclusively --no-lookups --quiet \
  --app '.venv/bin/python app.py' -o /tmp/energyshark-sagas
```

Tras el bootstrap, ejecutar `cdk diff` con los mismos contextos y revisar que
solo aparezca `EnergySharkProd-Sagas`. El despliegue autorizado será:

```bash
.venv/cli/node_modules/.bin/cdk deploy EnergySharkProd-Sagas \
  -c environment=prod -c deploymentScope=sagas \
  --exclusively --no-lookups --require-approval broadening \
  --parameters ExistingVpcId=<vpc-id> \
  --parameters ExistingSubnetId=<subnet-id> \
  --parameters ApplicationPrivateIp=<ip-privada-ec2>
```

No usar IP pública ni ejecutar `cdk deploy --all`. Mantener seller/buyer
desactivados y seguir la instalación/rollback de `E3-055-step-functions-iac.md`.

## Acciones que requieren `Resource: "*"`

- CloudFormation: validación, listados y límites de cuenta no admiten ARN.
- `sts:GetCallerIdentity` y `ecr:GetAuthorizationToken` no admiten ARN.
- EC2 `Describe*` no admite ARN. La creación y mutación de security groups se
  limita a la VPC productiva y a ARN de security group; ya no usa `Resource: *`.
- `logs:DescribeLogGroups` y `secretsmanager:GetRandomPassword` no ofrecen un
  recurso concreto.

## Autorización de security groups

`CreateSecurityGroup` autoriza dos recursos: la VPC existente exacta y el
security group todavía sin identificador. AWS advierte que exigir tags en esa
acción no es compatible con CloudFormation, por lo que el aislamiento inicial
se hace por cuenta, región y VPC.

El resource provider crea el grupo, revoca su egress predeterminado y luego
ejecuta `CreateTags` como una llamada independiente. Esa llamada no tiene por
qué exponer `ec2:CreateAction` ni incluir todas las etiquetas en el mismo lote.
Por eso `CreateTags` acepta lotes parciales, pero únicamente con las claves
`Project`, `Environment`, `ManagedBy` o claves reservadas `aws:*`; si aparecen
las tres claves propias, sus valores deben ser exactamente los del proyecto.
El prefijo `aws:` está reservado y no puede ser creado, cambiado ni eliminado
por el usuario.

La permissions boundary no repite `ec2:CreateAction=CreateSecurityGroup`.
Esa clave está diseñada para el etiquetado evaluado como parte de una acción de
creación, no para condicionar un `CreateTags` posterior. `StringEqualsIfExists`
solo acepta una clave ausente o coincidente. En el despliegue, CfnExecution
autorizó el mismo recurso y VPC mientras la boundary lo denegó, por lo que esta
fue la condición que no coincidió; el valor exacto recibido requiere decodificar
el mensaje de autorización. La boundary limita estas acciones al ARN de SG y a
la VPC productiva; CfnExecution conserva las restricciones de claves, valores,
fase y acceso reenviado.

Antes del etiquetado, `RevokeSecurityGroupEgress` y `DeleteSecurityGroup` solo
se autorizan sobre un SG de la VPC productiva, mediante acceso reenviado de un
servicio AWS y cuando falta la etiqueta reservada
`aws:cloudformation:stack-name`. Esto permite crear y también limpiar un grupo
fallido. Después del etiquetado, autorizar o revocar reglas, borrar tags o el
grupo exige `aws:cloudformation:stack-name=EnergySharkProd-Sagas`. La boundary
mantiene el mismo límite de VPC; la política efectiva es la intersección de
ambos documentos.

| Operación y fase | CfnExecution | Boundary | Resultado efectivo |
| --- | --- | --- | --- |
| Crear SG | Cuenta/región y VPC exacta | Mismo recurso y VPC | Permitido solo en la VPC productiva. |
| `CreateTags` posterior, lote parcial válido | Claves y valores permitidos, VPC exacta | SG y VPC exactos, sin condicionar `CreateAction` | Permitido. |
| Revocar egress o borrar antes de tags | Sin stack tag, VPC exacta y `ViaAWSService=true` | SG y VPC exactos | Permitido para recuperación. |
| Operar reglas o borrar después de tags | Stack tag `EnergySharkProd-Sagas` y VPC exacta | SG y VPC exactos | Permitido. |
| SG de otro stack o VPC | Denegado por tag o VPC | Denegado fuera de la VPC | Denegado. |

Referencias: [autorización EC2 por acción y recurso](https://docs.aws.amazon.com/service-authorization/latest/reference/list_ec2.html),
[etiquetado durante creación](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/supported-iam-actions-tagging.html)
y [limitación de CloudFormation con tags obligatorios](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-policy-examples.html).
CloudFormation documenta además el uso de sesiones de acceso reenviado en sus
[operaciones sobre recursos](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/fas-requests-and-permission-evaluation.html).

## Auditoría preventiva de recursos pendientes

La síntesis productiva contiene 13 Lambda Functions, dos máquinas Standard,
dos versiones, dos aliases, cuatro reglas de SG, tres políticas inline aún
dependientes de esos recursos y un instance profile. El ciclo requerido queda
cubierto así:

| Recursos | Cobertura comprobada |
| --- | --- |
| 13 Lambdas | Create/Get/Update/Delete, tags, concurrencia y PassRole; los roles de función ya incluyen ENI. |
| 4 reglas SG | Authorize/Revoke ingress y egress, después de etiquetar ambos grupos. |
| 2 máquinas | Create/Describe/Update/Delete/Tag/Untag y PassRole a Step Functions. Producción usa `EnergySharkProd-Sagas-Seller` y `EnergySharkProd-Sagas-Buyer`. |
| 2 versiones y 2 aliases | Publish/Delete y Create/Describe/Update/Delete; AWS autoriza estas acciones sobre el ARN de la máquina base y agrega el calificador `:N` o `:live`. |
| 3 políticas IAM | Put/Get/DeleteRolePolicy sobre roles `EnergySharkProd-Sagas-*`. |
| 1 instance profile | Create/Get/AddRole/RemoveRole/Delete; este tipo no posee propiedad Tags en CloudFormation. |

No se agregó `DescribeSecurityGroupRules` ni permisos Lambda adicionales: no
son requeridos por los recursos sintetizados ni existe un error real que los
justifique. Cualquier acción nueva debe surgir de Events/CloudTrail y revisarse
contra ambas políticas antes de concederla.

La eliminación de `ec2:CreateAction` en la boundary afecta a los cinco roles
solo como límite máximo: una boundary no concede acciones. Los roles de file e
image publishing, lookup y deploy no poseen permisos EC2 en sus políticas del
template estándar; únicamente CfnExecution puede ejercer estas acciones por su
política de identidad. Se mantiene el alcance a SG de esta cuenta/región y a la
VPC productiva.

### Obtener el contexto de una denegación

Si Events incluye `Encoded authorization failure message`, un administrador
con `sts:DecodeAuthorizationMessage` puede inspeccionar las claves evaluadas:

```bash
aws sts decode-authorization-message --profile <perfil-admin> \
  --encoded-message '<mensaje>' --query DecodedMessage --output text
```

Si no existe mensaje codificado, consultar CloudTrail por `CreateTags` y cruzar
`requestID`, SG y hora del evento. `requestParameters` confirma recursos y tags,
pero no siempre incluye todas las claves internas de autorización; el mensaje
decodificado es la fuente preferida para comprobar `ec2:CreateAction`.

## Riesgos y revisión manual

- `iam:PutRolePolicy` no permite limitar el contenido de una política inline.
  El prefijo de rol, `iam:PassRole`, la boundary de bootstrap y la revisión del
  change set reducen el riesgo, pero no reemplazan una boundary separada para
  roles de aplicación. Incorporarla exigiría cambiar el stack CDK.
- Los secretos tienen nombres explícitos `EnergySharkProd-Sagas-Database` y
  `EnergySharkProd-Sagas-Wallet`; sus ARN agregan el sufijo propio de Secrets
  Manager y siguen cubiertos por el prefijo IAM. Las máquinas también tienen
  nombres explícitos bajo `EnergySharkProd-Sagas-*`; los demás nombres físicos
  asignados por CloudFormation deben conservar el prefijo del stack.
- La boundary restringe deliberadamente el lookup role; por eso `--no-lookups`
  es obligatorio.
- Policy Simulator y Access Analyzer son controles previos; el primer deploy
  debe conservar aprobación manual y monitoreo de `AccessDenied`.
- La limpieza previa al etiquetado permite a CloudFormation borrar un SG sin
  tags de esta VPC. IAM no expone una identidad de stack confiable antes de que
  existan las etiquetas; por ello el riesgo residual se reduce con el trust del
  rol exclusivo para CloudFormation, el alcance único del stack, la condición
  `aws:ViaAWSService` y la revisión del change set. Un SG de E2 sin etiquetas
  no queda distinguible por IAM en esa fase y nunca debe incorporarse al change
  set de Sagas.

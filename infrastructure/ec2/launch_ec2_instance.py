"""Launch an Amazon EC2 instance with Security Group and IAM Instance Profile for MediStock.

Run ONLY after user approval of EC2 charges.
"""

import argparse
import boto3
from botocore.exceptions import ClientError


def get_latest_ubuntu_ami(ssm_client) -> str:
    """Resolve the latest official Ubuntu 24.04 LTS AMI ID from AWS SSM Parameter Store."""
    resp = ssm_client.get_parameter(
        Name="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
    )
    return resp["Parameter"]["Value"]


def ensure_security_group(ec2_client, name: str = "MediStock-Web-SG") -> str:
    vpcs = ec2_client.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"]
    vpc_id = vpcs[0]["VpcId"]
    existing = ec2_client.describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [name]}, {"Name": "vpc-id", "Values": [vpc_id]}]
    )["SecurityGroups"]
    if existing:
        return existing[0]["GroupId"]

    sg_id = ec2_client.create_security_group(
        GroupName=name,
        Description="MediStock Flask + Nginx security group (HTTP, HTTPS, SSH)",
        VpcId=vpc_id,
    )["GroupId"]
    ec2_client.authorize_security_group_ingress(
        GroupId=sg_id,
        IpPermissions=[
            {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
            {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
            {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
        ],
    )
    return sg_id


def main():
    parser = argparse.ArgumentParser(description="Launch MediStock EC2 web server.")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--key-name", required=True, help="Existing EC2 SSH key pair name")
    parser.add_argument("--instance-type", default="t3.micro")
    args = parser.parse_args()

    session = boto3.Session(region_name=args.region)
    ec2 = session.client("ec2")
    ssm = session.client("ssm")

    ami_id = get_latest_ubuntu_ami(ssm)
    sg_id = ensure_security_group(ec2)

    resp = ec2.run_instances(
        ImageId=ami_id,
        InstanceType=args.instance_type,
        KeyName=args.key_name,
        MinCount=1,
        MaxCount=1,
        SecurityGroupIds=[sg_id],
        IamInstanceProfile={"Name": "MediStock-EC2-InstanceProfile"},
        TagSpecifications=[
            {"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "MediStock-WebServer"}]}
        ],
    )
    instance_id = resp["Instances"][0]["InstanceId"]
    print(f"Launched EC2 instance {instance_id}. Waiting for running state...")
    ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id])
    desc = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"][0]["Instances"][0]
    print(f"Public IPv4: {desc.get('PublicIpAddress')}")
    print(f"Public DNS : {desc.get('PublicDnsName')}")


if __name__ == "__main__":
    main()

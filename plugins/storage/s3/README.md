# storage/s3

Uploads each rendered mp4 to S3, then hands out a short-lived presigned URL that Meta's servers
can fetch. The bucket itself stays private.

**Status:** ✅ working. Install with `pip install -e ".[s3]"`, which pulls in boto3.

## When uploads happen

- **Live `autoreel generate`** uploads straight after rendering. That way a publish job on
  another machine (GitHub Actions) can post the reel, even though the mp4 isn't in git.
- **`autoreel publish`** uploads any reel that has no stored copy yet, as long as the local file
  exists. If an upload fails during `generate`, nothing is lost: the next publish retries it.
- **Dry runs never upload.**

Objects are stored at `s3://$S3_BUCKET/$S3_PREFIX<reel_id>/reel.mp4`.

## Setup

1. **Create a bucket.** In S3 → Create bucket: leave *Block all public access* on, and pick a
   region close to you.
2. **Create a dedicated IAM user**, with access keys and only this policy:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
       "Resource": "arn:aws:s3:::YOUR_BUCKET/autoreel/*"
     }]
   }
   ```
3. **Fill in `.env`:** `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` (the bucket's
   region), `S3_BUCKET` and `S3_PREFIX`.
4. **Optionally, add a lifecycle rule** that expires objects under `autoreel/` after 30 days.
   Once a reel is published, Instagram keeps its own copy.

If you leave the key variables empty, boto3 falls back to its usual credential chain (an AWS
profile, or an instance or OIDC role).

## Details

- Presigned URLs use SigV4 and virtual-hosted addressing, as AWS recommends. The client is
  pinned to `AWS_REGION`; a URL signed for the wrong region is rejected when Meta fetches it.
- URLs expire after one hour, which is plenty for Meta's processing. Requests for longer are
  capped at SigV4's 7-day maximum.
- Every boto3 failure is raised as `StorageError`. `upload_file`'s own `S3UploadFailedError` is
  caught too, because it isn't a `ClientError`.

## Docs this is built from

- Presigned URLs with boto3: https://docs.aws.amazon.com/boto3/latest/guide/s3-presigned-urls.html
- Uploading files: https://docs.aws.amazon.com/boto3/latest/guide/s3-uploading-files.html
- Presigned URL limits (SigV4, 7 days): https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html
